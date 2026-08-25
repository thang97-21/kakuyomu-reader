(() => {
  const config = window.READER_CONFIG || {};
  // Deliberately localStorage, not sessionStorage: this is a single-reader
  // personal deployment (see template.yaml's RefreshTokenValidity comment),
  // so staying signed in across tab/browser restarts matters more than
  // keeping the token out of a persistent store. That's a real tradeoff —
  // anything with script execution on this origin can read these — accepted
  // on purpose here, not an oversight.
  const TOKEN_KEY = "kr.idToken", REFRESH_KEY = "kr.refreshToken", VERIFIER_KEY = "kr.pkceVerifier", STATE_KEY = "kr.oauthState";
  const encode = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = () => encode(crypto.getRandomValues(new Uint8Array(32)));
  const configured = () => config.cognitoDomain && config.cognitoClientId && config.cognitoRedirectUri;

  // The id_token is a JWT; its own exp claim is what actually governs
  // whether it's still good for calling the API — Cognito's access/id token
  // lifetime defaults to 60 minutes regardless of how long the refresh
  // token itself lasts, so this is checked separately from "is there a
  // refresh token at all."
  function isExpired(idToken) {
    try {
      const payload = JSON.parse(atob(idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
      return !payload.exp || Date.now() >= payload.exp * 1000 - 30000; // 30s clock-skew margin
    } catch {
      return true;
    }
  }

  async function exchangeToken(body) {
    const response = await fetch(`${config.cognitoDomain}/oauth2/token`, {method: "POST", headers: {"Content-Type": "application/x-www-form-urlencoded"}, body});
    if (!response.ok) throw new Error("Cognito token exchange failed");
    return response.json();
  }

  async function completeLogin() {
    const params = new URLSearchParams(location.search), code = params.get("code");
    if (!code) return;
    const verifier = sessionStorage.getItem(VERIFIER_KEY);
    if (!verifier || params.get("state") !== sessionStorage.getItem(STATE_KEY)) throw new Error("Invalid Cognito login response");
    const body = new URLSearchParams({grant_type: "authorization_code", client_id: config.cognitoClientId, code, redirect_uri: config.cognitoRedirectUri, code_verifier: verifier});
    const tokens = await exchangeToken(body);
    localStorage.setItem(TOKEN_KEY, tokens.id_token);
    if (tokens.refresh_token) localStorage.setItem(REFRESH_KEY, tokens.refresh_token);
    sessionStorage.removeItem(VERIFIER_KEY); sessionStorage.removeItem(STATE_KEY); history.replaceState({}, document.title, location.pathname + location.hash);
  }

  // A stored refresh token good for 60 days (template.yaml) is worthless if
  // nothing ever spends it — the id/access tokens it's meant to renew expire
  // in about an hour. Runs once at load (covers "closed the tab yesterday")
  // and on an interval (covers a tab left open past that hour).
  async function silentRefresh() {
    const refreshToken = localStorage.getItem(REFRESH_KEY);
    if (!refreshToken) return false;
    try {
      const body = new URLSearchParams({grant_type: "refresh_token", client_id: config.cognitoClientId, refresh_token: refreshToken});
      const tokens = await exchangeToken(body);
      localStorage.setItem(TOKEN_KEY, tokens.id_token);
      // Cognito only issues a new refresh_token here if refresh token
      // rotation is enabled on the app client (template.yaml leaves it
      // off — more moving parts than this deployment needs); otherwise the
      // original one just keeps being valid for the rest of its 60 days.
      if (tokens.refresh_token) localStorage.setItem(REFRESH_KEY, tokens.refresh_token);
      return true;
    } catch {
      // Refresh token itself expired, was revoked, or the network's down —
      // either way there's nothing left to silently fix. Clear the dead
      // state and let the app fall through to its normal signed-out screen.
      localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(REFRESH_KEY);
      return false;
    }
  }

  window.READER_AUTH_READY = (async () => {
    if (!configured()) return;
    await completeLogin();
    const stored = localStorage.getItem(TOKEN_KEY);
    if (!stored || isExpired(stored)) await silentRefresh();
    setInterval(silentRefresh, 45 * 60 * 1000);
  })();

  window.readerAuth = {
    token: () => localStorage.getItem(TOKEN_KEY),
    configured,
    async login() {
      if (!configured()) throw new Error("Missing frontend/config.js Cognito settings");
      const verifier = random(), digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)), state = random();
      sessionStorage.setItem(VERIFIER_KEY, verifier); sessionStorage.setItem(STATE_KEY, state);
      const params = new URLSearchParams({response_type: "code", client_id: config.cognitoClientId, redirect_uri: config.cognitoRedirectUri, scope: "openid email", code_challenge_method: "S256", code_challenge: encode(digest), state});
      location.assign(`${config.cognitoDomain}/login?${params}`);
    },
    logout() {
      localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(REFRESH_KEY);
      location.assign(`${config.cognitoDomain}/logout?${new URLSearchParams({client_id: config.cognitoClientId, logout_uri: config.cognitoRedirectUri})}`);
    }
  };
})();

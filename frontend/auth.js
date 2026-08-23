(() => {
  const config = window.READER_CONFIG || {};
  const TOKEN_KEY = "kr.idToken", VERIFIER_KEY = "kr.pkceVerifier", STATE_KEY = "kr.oauthState";
  const encode = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = () => encode(crypto.getRandomValues(new Uint8Array(32)));
  const configured = () => config.cognitoDomain && config.cognitoClientId && config.cognitoRedirectUri;
  async function completeLogin() {
    const params = new URLSearchParams(location.search), code = params.get("code");
    if (!code) return;
    const verifier = sessionStorage.getItem(VERIFIER_KEY);
    if (!verifier || params.get("state") !== sessionStorage.getItem(STATE_KEY)) throw new Error("Invalid Cognito login response");
    const body = new URLSearchParams({grant_type:"authorization_code", client_id:config.cognitoClientId, code, redirect_uri:config.cognitoRedirectUri, code_verifier:verifier});
    const response = await fetch(`${config.cognitoDomain}/oauth2/token`, {method:"POST", headers:{"Content-Type":"application/x-www-form-urlencoded"}, body});
    if (!response.ok) throw new Error("Cognito token exchange failed");
    sessionStorage.setItem(TOKEN_KEY, (await response.json()).id_token);
    sessionStorage.removeItem(VERIFIER_KEY); sessionStorage.removeItem(STATE_KEY); history.replaceState({}, document.title, location.pathname + location.hash);
  }
  window.READER_AUTH_READY = (async () => { if (configured()) await completeLogin(); })();
  window.readerAuth = {
    token: () => sessionStorage.getItem(TOKEN_KEY), configured,
    async login() {
      if (!configured()) throw new Error("Missing frontend/config.js Cognito settings");
      const verifier=random(), digest=await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)), state=random();
      sessionStorage.setItem(VERIFIER_KEY, verifier); sessionStorage.setItem(STATE_KEY, state);
      const params = new URLSearchParams({response_type:"code", client_id:config.cognitoClientId, redirect_uri:config.cognitoRedirectUri, scope:"openid email", code_challenge_method:"S256", code_challenge:encode(digest), state});
      location.assign(`${config.cognitoDomain}/login?${params}`);
    },
    logout() { sessionStorage.removeItem(TOKEN_KEY); location.assign(`${config.cognitoDomain}/logout?${new URLSearchParams({client_id:config.cognitoClientId, logout_uri:config.cognitoRedirectUri})}`); }
  };
})();

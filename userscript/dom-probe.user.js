// ==UserScript==
// @name         Kakuyomu DOM Probe (diagnostic only)
// @namespace    kakuyomu-reader
// @version      0.1
// @description  One-shot diagnostic: logs the real body-container selector and ruby markup shape on a live Kakuyomu episode page. Not the sync script — this only answers the open question from the plan's "Selector verification (do first)" step. Delete once kakuyomu-sync.user.js is written against confirmed selectors.
// @match        https://kakuyomu.jp/works/*/episodes/*
// @grant        none
// ==/UserScript==

(function () {
  "use strict";

  function textOf(el) {
    return el ? el.textContent.trim() : "";
  }

  function wordCount(str) {
    // Rough count; fine for clearing/missing the ~650-word reader-mode bar, not for anything more precise.
    return str.replace(/\s+/g, " ").trim().split(" ").filter(Boolean).length;
  }

  // 1. Find the best candidate body container: the element (other than <html>/<body>)
  //    with the most direct <p> children, since Kakuyomu's episode prose is almost
  //    certainly paragraph-tagged even if the wrapping class name is unknown.
  let best = null;
  let bestCount = 0;
  document.querySelectorAll("body *").forEach((el) => {
    const pCount = el.querySelectorAll(":scope > p").length;
    if (pCount > bestCount) {
      bestCount = pCount;
      best = el;
    }
  });

  console.log("=== Kakuyomu DOM Probe ===");
  if (best) {
    console.log("Best body-container candidate:", best);
    console.log("  tag:", best.tagName, "| id:", best.id || "(none)", "| class:", best.className || "(none)");
    console.log("  direct <p> children:", bestCount);
    console.log("  word count:", wordCount(textOf(best)), "(Chrome reader-mode wants >= 650)");
  } else {
    console.warn("No element with direct <p> children found — episode body may not use <p> tags. Inspect manually.");
  }

  // 2. Ruby markup shape — log the raw HTML of the first few <ruby> elements found
  //    anywhere on the page, so we can see bare-text-vs-<rb> and whether <rp> is present.
  const rubyEls = document.querySelectorAll("ruby");
  console.log(`Found ${rubyEls.length} <ruby> element(s) on this page.`);
  rubyEls.forEach((el, i) => {
    if (i < 5) {
      console.log(`  ruby[${i}] outerHTML:`, el.outerHTML);
    }
  });
  if (rubyEls.length === 0) {
    console.log("  (No ruby on this episode — try a different chapter; not every chapter uses furigana.)");
  }

  // 3. Title elements, for completeness (series title / episode title selectors).
  console.log("document.title:", document.title);
  const h1 = document.querySelector("h1");
  console.log("First <h1> on page:", h1 ? h1.outerHTML : "(none found)");

  console.log("=== End probe — copy this block back for selector confirmation ===");
})();

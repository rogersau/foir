/**
 * Standalone entry point for `/pair` — mounts the Preact Pair Device page.
 *
 * Mirrors the stylesheet loading in `app/static/pair.html` via the imported
 * `pair.css` bundle (reader styles plus the page's inline rules).
 */

import { render } from "preact";

import "../styles/pair.css";
import { PairApp } from "../pair/PairApp";

const container = document.getElementById("app");

if (container) {
  render(<PairApp />, container);
}

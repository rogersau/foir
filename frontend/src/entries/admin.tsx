/**
 * Standalone entry point for `/admin` — mounts the Preact Admin Console.
 *
 * Mirrors the stylesheet loading in `app/static/admin.html` (which links the
 * full reader stylesheet) via the imported `admin.css` bundle.
 */

import { render } from "preact";

import "../styles/admin.css";
import { AdminApp } from "../admin/AdminApp";

const container = document.getElementById("app");

if (container) {
  render(<AdminApp />, container);
}

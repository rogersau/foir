/**
 * Reader entry point for `/` — mounts the Preact shell and registers the PWA
 * service worker. The modular reader stylesheet is imported here so Vite emits
 * one content-hashed CSS bundle for the whole app shell.
 */

import { render } from "preact";

import "../styles/index.css";
import { App } from "../App";
import { initPwaInstallListener, registerPwa } from "../lib/pwa";

initPwaInstallListener();
registerPwa();
render(<App />, document.getElementById("app")!);

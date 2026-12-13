/**
 * Transient FOIR toast.
 *
 * The state layer owns the 3s auto-dismiss timer; this component simply
 * reflects `toastState`. Class names keep the legacy contract (`toast`,
 * `hidden`) plus the `show` / `error` modifiers so either stylesheet variant
 * renders identically: errors are prefixed with `! ` like `app.js` did.
 */

import { toastState } from "../state/app";

export function Toast() {
  const toast = toastState.value;

  const classes = ["toast"];
  if (toast.visible) {
    classes.push("show");
  } else {
    classes.push("hidden");
  }
  if (toast.isError) classes.push("error");

  return (
    <div id="toast" class={classes.join(" ")} role="status" aria-live="polite">
      {toast.isError ? `! ${toast.message}` : toast.message}
    </div>
  );
}

export default Toast;

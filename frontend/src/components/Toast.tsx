/**
 * Transient FOIR toast.
 *
 * The state layer owns the 3s auto-dismiss timer; this component simply
 * reflects `toastState`. Class names keep the legacy contract (`toast`,
 * `hidden`) plus the `show` / `error` modifiers so either stylesheet variant
 * renders identically: errors are prefixed with `! ` like `app.js` did.
 */

import { toastState, triggerToastAction } from "../state/app";

export function Toast() {
  const toast = toastState.value;

  const classes = ["toast"];
  if (toast.visible) {
    classes.push("show");
  } else {
    classes.push("hidden");
  }
  if (toast.isError) classes.push("error");
  if (toast.action) classes.push("toast-has-action");

  return (
    <div id="toast" class={classes.join(" ")} role="status" aria-live="polite">
      <span class="toast-msg">
        {toast.isError ? `! ${toast.message}` : toast.message}
      </span>
      {toast.action ? (
        <button
          type="button"
          class="toast-action-btn"
          disabled={toast.actionPending}
          onClick={() => void triggerToastAction()}
        >
          {toast.actionPending ? toast.action.pendingLabel || "Working…" : toast.action.label}
        </button>
      ) : null}
    </div>
  );
}

export default Toast;

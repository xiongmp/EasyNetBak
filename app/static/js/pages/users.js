window.NB = window.NB || {};

(function (global) {
  "use strict";

  const NB = global.NB;

  NB.ready(function initUserStatusSwitches() {
    const cleanups = [];

    cleanups.push(NB.delegate(document, "change", "[data-user-status-switch]", function (_event, input) {
      const form = input.closest("form");
      if (!form) return;

      if (input.checked) {
        HTMLFormElement.prototype.submit.call(form);
        return;
      }

      // Keep the switch on while the confirmation dialog is open. If the user
      // cancels, the visible state therefore remains aligned with the server.
      input.checked = true;
      if (typeof NB.confirm !== "function") {
        input.checked = false;
        HTMLFormElement.prototype.submit.call(form);
        return;
      }

      NB.confirm({
        title: NB.t("js.ui_feedback.confirm_action"),
        message: input.dataset.confirmMsg || NB.t("js.ui_feedback.perform_this_action"),
        confirmBtnText: NB.t("js.ui_feedback.confirm"),
        confirmBtnClass: "btn-danger",
        onConfirm: function () {
          input.checked = false;
          HTMLFormElement.prototype.submit.call(form);
        },
      });
    }));

    return function cleanupUserStatusSwitches() {
      cleanups.reverse().forEach((cleanup) => cleanup());
    };
  }, { name: "users-status-switches" });
})(window);

// SPDX-License-Identifier: GPL-3.0-or-later
import { reactive } from "vue";

export function useSnackbar() {
  const snackbar = reactive({
    show: false,
    text: "",
    color: "success",
    timeout: 3200,
  });

  function notify(text, color = "success", timeout = 3200) {
    snackbar.text = String(text || "");
    snackbar.color = color;
    snackbar.timeout = timeout;
    snackbar.show = true;
  }

  return {
    snackbar,
    notify,
    success: (msg) => notify(msg, "success"),
    info: (msg) => notify(msg, "info"),
    warning: (msg) => notify(msg, "warning", 4000),
    error: (msg) => notify(msg, "error", 4800),
  };
}

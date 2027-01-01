import { onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watchEffect } from "vue";

// MoviePilot v3.1's desktop activator and mobile search dialog share the same input ID.
// Require their specific wrappers too: if the host changes the markup, leave its search alone.
const hostInput = "input#global-media-search.search-native-input[type='text']";
const desktopInput = `.search-desktop-activator .search-input-wrapper > ${hostInput}`;
const dialogInput = `.search-dialog .search-header .search-input-wrapper > ${hostInput}`;
const hostInputs = `${desktopInput}, ${dialogInput}`;

export function useMoviePilotSearch(isChartsVisible, onSearch) {
  const mounted = ref(false);
  onMounted(() => { mounted.value = true; });
  onActivated(() => { mounted.value = true; });
  onDeactivated(() => { mounted.value = false; });
  onBeforeUnmount(() => { mounted.value = false; });

  watchEffect((onCleanup) => {
    if (!mounted.value || !isChartsVisible()) return;
    const controller = new AbortController();
    const options = { capture: true, signal: controller.signal };
    onCleanup(() => controller.abort());

    function stopHost(event) {
      event.stopPropagation();
      event.stopImmediatePropagation();
    }

    function submitSearch(event, input) {
      const keyword = input?.value.trim();
      if (!keyword) return;
      event.preventDefault();
      stopHost(event);
      if (input.composing) return;

      // Use the host input's own Escape handler to close its dropdown or fullscreen dialog.
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      onSearch(keyword);
    }

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || !event.target.matches?.(hostInputs)) return;
      // Keep the browser's IME candidate selection but do not call the host's Enter handler.
      if (event.isComposing || event.keyCode === 229 || event.target.composing) {
        stopHost(event);
        return;
      }
      submitSearch(event, event.target);
    }, options);

    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!form.matches?.("form")) return;
      const input = form.querySelector(hostInputs);
      if (input?.form === form) submitSearch(event, input);
    }, options);

    document.addEventListener("click", (event) => {
      const button = event.target.closest?.(".search-dialog .search-header .search-submit-btn");
      const input = button?.closest(".search-input-wrapper")?.querySelector(dialogInput);
      if (input) submitSearch(event, input);
    }, options);
  }, { flush: "sync" });
}

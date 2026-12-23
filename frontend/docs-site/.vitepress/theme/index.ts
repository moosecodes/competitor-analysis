import type { Theme } from "vitepress";
import { onContentUpdated } from "vitepress";
import DefaultTheme from "vitepress/theme";
import { onMounted } from "vue";

import { drawDiagrams } from "./mermaid";
import "./style.css";

export default {
  extends: DefaultTheme,
  setup() {
    // the first page, then every page navigated to
    onMounted(drawDiagrams);
    onContentUpdated(drawDiagrams);
  },
} satisfies Theme;

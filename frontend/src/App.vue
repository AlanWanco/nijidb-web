<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, RouterView, useRoute, useRouter } from "vue-router";
import PalettePicker from "./components/PalettePicker.vue";
import { currentLanguage, languageOptions, locale, setLocale, t } from "./i18n";
import { STAFF_TABS, staffMissingCount, staffTabPath } from "./staff/tabs";
import { effectiveFlavor, normalizeTheme, paletteFor } from "./theme";

const route = useRoute();
const router = useRouter();
const savedTheme = normalizeTheme(localStorage.getItem("theme"));
const theme = ref(savedTheme);
const colorScheme = window.matchMedia("(prefers-color-scheme: dark)");
const systemDark = ref(colorScheme.matches);
const flavor = computed(() => effectiveFlavor(theme.value, systemDark.value));
const palette = ref(localStorage.getItem(`palette-${flavor.value}`) || "mauve");
const themeOptions = computed(() => [
  { value: "system", label: t("自动"), description: t("跟随系统设置") },
  { value: "latte", label: t("日间"), description: t("浅色模式") },
  { value: "mocha", label: t("夜间"), description: t("深色模式") },
]);
const languageMenuOpen = ref(false);
const staffMenuOpen = ref(false);
const archiveTransition = ref(false);
const isStaffRoute = computed(() => route.path === "/staff" || route.path.startsWith("/staff/"));
const activeStaffTab = computed(() => (isStaffRoute.value ? String(route.params.tab || "overview") : ""));
const globalSearchOpen = ref(false);
const globalSearchQuery = ref("");
const globalSearchInput = ref(null);
let archiveTransitionTimer = 0;
document.documentElement.dataset.theme = theme.value;

const globalSearchContext = computed(() => {
  const path = route.path;
  if (path === "/music" || path.startsWith("/release/")) {
    return {
      path: "/music",
      label: t("音乐档案"),
      placeholder: t("搜索标题或艺术家"),
    };
  }
  if (path === "/collabo" || path.startsWith("/collabo/")) {
    return {
      path: "/collabo",
      label: t("联动立绘档案"),
      placeholder: t("搜索联动、成员或合作方"),
    };
  }
  if (path === "/news" || path.startsWith("/news/")) {
    return {
      path: "/news",
      label: t("官网新闻"),
      placeholder: t("搜索新闻标题、摘要、正文或标签"),
    };
  }
  return null;
});

function accentInk(hex) {
  const channels = [1, 3, 5].map(index => Number.parseInt(hex.slice(index, index + 2), 16) / 255);
  const linear = channels.map(channel => channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2] > 0.55 ? "#11111b" : "#fff";
}

function applyTheme() {
  const current = paletteFor(flavor.value, palette.value);
  palette.value = current[0];
  document.documentElement.dataset.theme = theme.value;
  document.documentElement.dataset.palette = current[0];
  document.documentElement.style.setProperty("--accent", current[2]);
  document.documentElement.style.setProperty("--accent-ink", accentInk(current[2]));
  localStorage.setItem(`palette-${flavor.value}`, current[0]);
}

function setPalette(key) {
  palette.value = key;
  applyTheme();
}

function setTheme(nextTheme) {
  if (!themeOptions.value.some(option => option.value === nextTheme)) return;
  theme.value = nextTheme;
  localStorage.setItem("theme", theme.value);
  applyTheme();
}

function chooseLanguage(nextLocale) {
  setLocale(nextLocale);
  languageMenuOpen.value = false;
}

function openGlobalSearch() {
  if (!globalSearchContext.value) return;
  globalSearchQuery.value = typeof route.query.q === "string" ? route.query.q : "";
  globalSearchOpen.value = true;
  document.body.classList.add("global-search-open");
  nextTick(() => {
    globalSearchInput.value?.focus();
    globalSearchInput.value?.select();
  });
}

function closeGlobalSearch() {
  globalSearchOpen.value = false;
  document.body.classList.remove("global-search-open");
}

function submitGlobalSearch() {
  const context = globalSearchContext.value;
  if (!context) return;
  const query = globalSearchQuery.value.trim();
  const nextRouteQuery = { ...route.query };
  delete nextRouteQuery.page;
  if (query) nextRouteQuery.q = query;
  else delete nextRouteQuery.q;
  closeGlobalSearch();
  router.push({
    path: context.path,
    query: nextRouteQuery,
  });
}

function skipToMainContent() {
  document.getElementById("main-content")?.focus();
}

function handleGlobalSearchKeydown(event) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    if (!globalSearchContext.value) return;
    event.preventDefault();
    openGlobalSearch();
    return;
  }
  if (globalSearchOpen.value && event.key === "Escape") {
    event.preventDefault();
    closeGlobalSearch();
  }
}

function prepareArchiveTransition(targetPath, event) {
  if (
    route.path === targetPath ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey
  )
    return;
  archiveTransition.value = true;
  window.clearTimeout(archiveTransitionTimer);
  archiveTransitionTimer = window.setTimeout(() => {
    archiveTransition.value = false;
    archiveTransitionTimer = 0;
  }, 500);
}

function handleStaffNavClick(targetPath, event) {
  staffMenuOpen.value = false;
  prepareArchiveTransition(targetPath, event);
}

function handleStaffMenuFocusOut(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    staffMenuOpen.value = false;
  }
}

function handleSchemeChange(event) {
  systemDark.value = event.matches;
}

watch(flavor, () => {
  palette.value = localStorage.getItem(`palette-${flavor.value}`) || "mauve";
  applyTheme();
});

watch(() => route.path, (nextPath, previousPath) => {
  if (nextPath !== previousPath && globalSearchOpen.value) closeGlobalSearch();
  staffMenuOpen.value = false;
});

onMounted(() => {
  applyTheme();
  colorScheme.addEventListener("change", handleSchemeChange);
  window.addEventListener("keydown", handleGlobalSearchKeydown);
});

onBeforeUnmount(() => {
  colorScheme.removeEventListener("change", handleSchemeChange);
  window.removeEventListener("keydown", handleGlobalSearchKeydown);
  document.body.classList.remove("global-search-open");
  window.clearTimeout(archiveTransitionTimer);
});
</script>

<template>
  <div class="app-shell">
    <a class="skip-link" href="#main-content" @click.prevent="skipToMainContent">{{ t("跳到主内容") }}</a>
    <header class="site-header">
      <div class="brand-area">
        <RouterLink class="brand" to="/">
          <span class="brand-mark" aria-hidden="true"><b>虹</b><i></i></span>
          <span class="brand-copy"><strong>NIJIGASAKI DB</strong><small>NIJIGASAKI DATA ARCHIVE</small></span>
        </RouterLink>
        <nav class="section-nav" :aria-label="t('内容分类')">
          <RouterLink class="music-link" to="/music" @click="prepareArchiveTransition('/music', $event)">{{ t("音乐档案") }}</RouterLink>
          <RouterLink class="program-link" to="/programs" @click="prepareArchiveTransition('/programs', $event)">{{ t("节目档案") }}</RouterLink>
          <RouterLink class="illustration-link" to="/collabo" @click="prepareArchiveTransition('/collabo', $event)">{{ t("联动立绘") }}</RouterLink>
          <RouterLink class="news-link" to="/news" @click="prepareArchiveTransition('/news', $event)">{{ t("官网新闻") }}</RouterLink>
          <div
            class="section-nav-dropdown"
            :class="{ open: staffMenuOpen }"
            @mouseenter="staffMenuOpen = true"
            @mouseleave="staffMenuOpen = false"
            @focusout="handleStaffMenuFocusOut"
          >
            <RouterLink
              class="staff-link"
              :class="{ 'router-link-active': isStaffRoute }"
              to="/staff"
              aria-haspopup="menu"
              :aria-expanded="String(staffMenuOpen)"
              @click="handleStaffNavClick('/staff', $event)"
            >
              <span>{{ t("Staff 档案") }}</span>
              <svg class="section-nav-caret" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5 6 7.5 9 4.5"></path></svg>
            </RouterLink>
            <div class="section-nav-menu" role="menu" :aria-label="t('Staff 档案')">
              <div class="section-nav-menu-panel">
                <RouterLink
                  v-for="tab in STAFF_TABS"
                  :key="tab.key"
                  class="section-nav-menu-item"
                  :class="{ active: activeStaffTab === tab.key }"
                  :to="staffTabPath(tab.key)"
                  role="menuitem"
                  @click="staffMenuOpen = false"
                >
                  <span>{{ tab.label }}</span>
                  <span v-if="tab.key === 'missing' && staffMissingCount !== null" class="staff-nav-badge">{{ staffMissingCount }}</span>
                </RouterLink>
              </div>
            </div>
          </div>
        </nav>
      </div>
      <nav class="site-nav">
        <RouterLink class="site-settings-link" to="/admin" :aria-label="t('设置')" :title="t('设置')">
           <svg class="site-settings-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m12 2 1.3 2.2 2.5.7 2.2-1.2 2.3 2.3-1.2 2.2.7 2.5L22 12l-2.2 1.3-.7 2.5 1.2 2.2-2.3 2.3-2.2-1.2-2.5.7L12 22l-1.3-2.2-2.5-.7-2.2 1.2-2.3-2.3 1.2-2.2-.7-2.5L2 12l2.2-1.3.7-2.5-1.2-2.2L6 3.7l2.2 1.2 2.5-.7L12 2Z"></path><circle cx="12" cy="12" r="3.2"></circle></svg>
           <span>{{ t("设置") }}</span>
         </RouterLink>
         <details class="language-picker" :open="languageMenuOpen" @toggle="languageMenuOpen = $event.currentTarget.open">
           <summary class="language-picker-button" :aria-label="t('选择语言')" :title="t('选择语言')">
             <svg class="language-picker-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M3 12h18M12 3c2.5 2.5 3.8 5.5 3.8 9s-1.3 6.5-3.8 9c-2.5-2.5-3.8-5.5-3.8-9S9.5 5.5 12 3Z"></path></svg>
             <span>{{ currentLanguage.label }}</span>
           </summary>
           <div class="language-picker-menu" role="menu" :aria-label="t('选择语言')">
             <button v-for="option in languageOptions" :key="option.value" type="button" role="menuitemradio" :aria-checked="locale === option.value" :class="{ selected: locale === option.value }" @click="chooseLanguage(option.value)">{{ option.label }}</button>
           </div>
         </details>
         <span class="nav-divider" aria-hidden="true"></span>
         <div class="theme-switch" role="group" :aria-label="t('显示模式')">
          <button v-for="option in themeOptions" :key="option.value" type="button" :class="{ selected: theme === option.value }" :aria-pressed="theme === option.value" :aria-label="option.label" :title="option.description" @click="setTheme(option.value)">
            <svg v-if="option.value === 'system'" class="theme-switch-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="13" rx="2"></rect><path d="M8 21h8m-4-4v4"></path></svg>
            <svg v-else-if="option.value === 'latte'" class="theme-switch-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3.5"></circle><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4m11.4-11.4 1.4-1.4"></path></svg>
            <svg v-else class="theme-switch-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.8A8.5 8.5 0 1 1 9.2 3.5a6.8 6.8 0 0 0 11.3 11.3Z"></path></svg>
            <span>{{ option.label }}</span>
          </button>
        </div>
        <PalettePicker :flavor="flavor" :selected="palette" @select="setPalette" />
      </nav>
    </header>
    <nav v-if="isStaffRoute" class="staff-subnav" :aria-label="t('Staff 档案')">
      <div class="staff-subnav-inner">
        <RouterLink
          v-for="tab in STAFF_TABS"
          :key="tab.key"
          class="staff-subnav-link"
          :class="{ active: activeStaffTab === tab.key }"
          :to="staffTabPath(tab.key)"
        >
          <span>{{ tab.label }}</span>
          <span v-if="tab.key === 'missing' && staffMissingCount !== null" class="staff-nav-badge">{{ staffMissingCount }}</span>
        </RouterLink>
      </div>
    </nav>
    <RouterView v-slot="{ Component, route: viewRoute }">
      <Transition v-if="archiveTransition && viewRoute.meta.pageTransition" name="route-content" mode="out-in" appear>
        <component :is="Component" />
      </Transition>
      <component v-else :is="Component" />
    </RouterView>
    <Teleport to="body">
      <Transition name="global-search">
        <div v-if="globalSearchOpen && globalSearchContext" class="global-search-layer" @click.self="closeGlobalSearch">
        <section class="global-search-dialog" role="dialog" aria-modal="true" :aria-label="globalSearchContext.label" @keydown.esc.prevent="closeGlobalSearch">
          <div class="global-search-heading">
            <div>
              <p class="global-search-eyebrow">SEARCH / INDEX</p>
              <h2>{{ globalSearchContext.label }}</h2>
            </div>
            <button class="global-search-close" type="button" :aria-label="t('关闭')" @click="closeGlobalSearch">×</button>
          </div>
          <form class="global-search-form" @submit.prevent="submitGlobalSearch">
            <svg class="global-search-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.5"></circle><path d="m16 16 4.5 4.5"></path></svg>
            <input
              ref="globalSearchInput"
              v-model="globalSearchQuery"
              type="search"
              autocomplete="off"
              :placeholder="globalSearchContext.placeholder"
              :aria-label="globalSearchContext.placeholder"
            >
            <kbd class="global-search-shortcut" aria-hidden="true">Ctrl+K</kbd>
            <kbd class="global-search-enter" aria-hidden="true">↵</kbd>
            <button class="global-search-submit" type="submit">{{ t("搜索") }} <span aria-hidden="true">↗</span></button>
          </form>
          <div class="global-search-footer">
            <span>{{ t("搜索档案") }}</span>
            <span><kbd>ESC</kbd> {{ t("关闭") }}</span>
          </div>
        </section>
        </div>
      </Transition>
    </Teleport>
    <footer>
       <span v-if="route.path === '/music'" class="footer-source"><strong class="footer-title">{{ t("数据源：") }}</strong><a href="https://www.lovelive-anime.jp/nijigasaki/cd.php" target="_blank" rel="noopener noreferrer">lovelive-anime.jp</a></span>
       <span v-if="route.path.startsWith('/news')" class="footer-source"><strong class="footer-title">{{ t("数据源：") }}</strong><a href="https://www.lovelive-anime.jp/nijigasaki/topics.php" target="_blank" rel="noopener noreferrer">lovelive-anime.jp/topics.php</a></span>
       <span v-if="route.path === '/music' || route.path.startsWith('/news')" class="footer-divider" aria-hidden="true"></span>
         <span class="footer-title">{{ t("友链：") }}</span>
        <span class="footer-links">
          <a href="https://events.nijigaku.fans/" target="_blank" rel="noopener noreferrer">Nijigaku Events</a>
          <a href="https://ll-fans.jp/" target="_blank" rel="noopener noreferrer">LL-Fans</a>
          <a href="https://anilive.nekoss.cn/" target="_blank" rel="noopener noreferrer">AniLive</a>
          <a href="https://anilive-library.nekoss.cn/" target="_blank" rel="noopener noreferrer">AniLive Library</a>
        </span>
        <span class="footer-divider" aria-hidden="true"></span>
        <a class="footer-main-link" href="https://alanwanco.xyz/" target="_blank" rel="noopener noreferrer">alanwanco.xyz</a>
        <span class="footer-divider footer-project-divider" aria-hidden="true"></span>
         <span class="footer-title">{{ t("项目地址：") }}</span>
        <a class="footer-repo-link" href="https://github.com/AlanWanco/nijidb-web" target="_blank" rel="noopener noreferrer">
          <svg class="footer-github-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 .5a12 12 0 0 0-3.79 23.39c.6.11.82-.26.82-.58v-2.04c-3.34.73-4.04-1.61-4.04-1.61-.55-1.39-1.34-1.76-1.34-1.76-1.09-.75.08-.74.08-.74 1.2.09 1.84 1.23 1.84 1.23 1.07 1.83 2.8 1.3 3.48.99.11-.77.42-1.3.76-1.6-2.67-.3-5.47-1.34-5.47-5.93 0-1.31.47-2.38 1.23-3.22-.12-.3-.53-1.52.12-3.17 0 0 1-.32 3.3 1.23a11.5 11.5 0 0 1 6 0c2.3-1.55 3.3-1.23 3.3-1.23.65 1.65.24 2.87.12 3.17.77.84 1.23 1.91 1.23 3.22 0 4.6-2.8 5.62-5.48 5.92.43.37.82 1.1.82 2.22v3.29c0 .32.22.7.83.58A12 12 0 0 0 12 .5Z"/></svg>
          <span>github.com/AlanWanco/nijidb-web</span>
        </a>
      </footer>
  </div>
</template>

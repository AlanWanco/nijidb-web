<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import "../staff/staff.css";
import { mountStaffApp } from "../staff/staffApp";
import { staffMissingCount } from "../staff/tabs";

const route = useRoute();
const router = useRouter();

const appEl = ref(null);
const drawerBackdropEl = ref(null);
const drawerEyebrowEl = ref(null);
const drawerTitleEl = ref(null);
const drawerBodyEl = ref(null);
const drawerCloseEl = ref(null);

let controller = null;

onMounted(() => {
  controller = mountStaffApp({
    appEl: appEl.value,
    drawerBackdropEl: drawerBackdropEl.value,
    drawerEyebrowEl: drawerEyebrowEl.value,
    drawerTitleEl: drawerTitleEl.value,
    drawerBodyEl: drawerBodyEl.value,
    drawerCloseEl: drawerCloseEl.value,
    router,
    route,
    onMissingCount(count) {
      staffMissingCount.value = count;
    },
  });
});

watch(
  () => route.fullPath,
  (_, previousPath) => {
    controller?.syncFromRoute(route, router.resolve(previousPath));
  },
);

onBeforeUnmount(() => {
  controller?.unmount();
  controller = null;
});
</script>

<template>
  <div class="staff-workspace">
    <main id="main-content" tabindex="-1" ref="appEl" class="page"></main>

    <dialog ref="drawerBackdropEl" class="detail-modal staff-detail-modal" aria-labelledby="staff-detail-title">
      <div class="drawer-head">
        <div>
          <div ref="drawerEyebrowEl" class="eyebrow" style="color: var(--accent)"></div>
          <h2 id="staff-detail-title" ref="drawerTitleEl"></h2>
        </div>
        <button ref="drawerCloseEl" class="drawer-close" type="button" aria-label="关闭">×</button>
      </div>
      <div ref="drawerBodyEl" class="drawer-body"></div>
    </dialog>
  </div>
</template>

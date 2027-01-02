<template>
  <span v-if="verdict" class="ph-link-check" :class="`ph-link-check--${verdict.status}`" :title="verdict.reason || undefined">
    {{ labels[verdict.status] }}
  </span>
</template>

<script setup>
defineProps({ verdict: Object });
const labels = { checking: "检测中", valid: "有效", invalid: "已失效", unknown: "未验证" };
</script>

<style scoped>
.ph-link-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: .6875rem;
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), .66);
  background: rgba(var(--v-theme-on-surface), .06);
  transition: background-color .18s ease, color .18s ease;
}
.ph-link-check::before { content: ''; width: 4px; height: 4px; border-radius: 50%; background: currentColor; }
.ph-link-check--valid { color: rgb(var(--v-theme-success)); background: rgba(var(--v-theme-success), .12); }
.ph-link-check--invalid { color: rgb(var(--v-theme-error)); background: rgba(var(--v-theme-error), .13); }
@media (prefers-reduced-motion: no-preference) {
  .ph-link-check--checking::before { animation: ph-check-pulse 1.2s ease-in-out infinite alternate; }
}
@keyframes ph-check-pulse { to { opacity: .28; } }
</style>
EOF
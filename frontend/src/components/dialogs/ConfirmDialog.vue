<template>
  <v-dialog
    :model-value="modelValue"
    max-width="460"
    :persistent="loading"
    @update:model-value="onToggle"
  >
    <v-card rounded="lg" class="panhub-ui">
      <v-card-title class="d-flex align-center ga-2 px-4 py-3 text-subtitle-1 font-weight-bold">
        <v-avatar :color="color" variant="tonal" size="30">
          <v-icon :icon="icon" size="18" />
        </v-avatar>
        <span class="text-truncate">{{ title }}</span>
      </v-card-title>
      <v-divider />
      <v-card-text class="px-4 py-4">
        <div class="text-body-2" style="line-height: 1.6;">
          {{ message }}
        </div>
        <v-alert
          v-if="warningText"
          :type="alertType"
          variant="tonal"
          density="compact"
          class="mt-3 text-caption"
        >
          {{ warningText }}
        </v-alert>
        <ul v-if="details && details.length" class="ph-confirm-list mt-3 text-caption">
          <li v-for="(item, idx) in details" :key="idx">
            {{ item }}
          </li>
        </ul>
      </v-card-text>
      <v-divider />
      <v-card-actions class="px-4 py-2">
        <v-spacer />
        <v-btn
          variant="text"
          size="small"
          :disabled="loading"
          @click="emit('cancel'); emit('update:modelValue', false)"
        >
          {{ cancelText }}
        </v-btn>
        <v-btn
          :color="color"
          variant="flat"
          size="small"
          :loading="loading"
          @click="emit('confirm')"
        >
          {{ confirmText }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, default: "确认操作" },
  message: { type: String, default: "" },
  warningText: { type: String, default: "" },
  details: { type: Array, default: () => [] },
  confirmText: { type: String, default: "确认" },
  cancelText: { type: String, default: "取消" },
  color: { type: String, default: "error" },
  alertType: { type: String, default: "warning" },
  icon: { type: String, default: "mdi-alert-circle-outline" },
  loading: { type: Boolean, default: false },
});

const emit = defineEmits(["update:modelValue", "confirm", "cancel"]);

function onToggle(val) {
  emit("update:modelValue", val);
  if (!val) {
    emit("cancel");
  }
}
</script>

<style scoped>
.ph-confirm-list {
  margin: 0;
  padding-left: 18px;
  color: rgba(var(--v-theme-on-surface), 0.78);
  line-height: 1.55;
}
</style>

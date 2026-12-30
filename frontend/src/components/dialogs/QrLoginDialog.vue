<template>
  <v-dialog
    :model-value="modelValue"
    max-width="440"
    persistent
    @update:model-value="onDialogToggle"
  >
    <v-card rounded="lg">
      <v-card-item>
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="36">
            <v-icon icon="mdi-qrcode-scan" size="20" />
          </v-avatar>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">
          115 网盘扫码登录
        </v-card-title>
        <v-card-subtitle class="text-caption">
          {{ accountId ? `绑定到账号：${accountName || accountId}` : "登录成功后将自动创建或更新账号凭据" }}
        </v-card-subtitle>
        <template #append>
          <v-btn icon="mdi-close" variant="text" size="small" @click="handleClose" />
        </template>
      </v-card-item>

      <v-divider />

      <v-card-text class="pt-4">
        <v-text-field
          v-if="!accountId"
          v-model="localName"
          label="账号名称"
          placeholder="例如：115 主账号"
          density="compact"
          variant="outlined"
          hide-details="auto"
          class="mb-4"
          :disabled="loading || status === 'confirmed'"
        />

        <div class="d-flex flex-column align-center justify-center py-2">
          <div class="qr-frame d-flex align-center justify-center rounded-lg border pa-3">
            <v-progress-circular
              v-if="loading"
              indeterminate
              color="primary"
              size="42"
            />
            <img
              v-else-if="qrImage"
              :src="qrImage"
              alt="115 扫码登录二维码"
              class="qr-image"
            />
            <div v-else-if="qrContent" class="text-center pa-3">
              <v-icon icon="mdi-qrcode" size="48" color="primary" class="mb-2" />
              <div class="text-caption text-medium-emphasis text-break">
                {{ qrContent }}
              </div>
              <v-btn
                size="x-small"
                variant="tonal"
                color="primary"
                class="mt-2"
                prepend-icon="mdi-content-copy"
                @click="copyQrContent"
              >
                复制二维码链接
              </v-btn>
            </div>
            <div v-else class="text-center text-medium-emphasis pa-4">
              <v-icon icon="mdi-qrcode-remove" size="44" class="mb-2" />
              <div class="text-caption">点击下方按钮获取二维码</div>
            </div>
          </div>

          <v-chip
            :color="statusMeta.color"
            variant="tonal"
            size="small"
            class="mt-3"
            :prepend-icon="statusMeta.icon"
          >
            {{ statusMessage || statusMeta.label }}
          </v-chip>

          <div
            v-if="remainingSeconds > 0 && (status === 'pending' || status === 'scanned')"
            class="text-caption text-medium-emphasis mt-1"
          >
            二维码有效期剩余 {{ remainingSeconds }} 秒
          </div>

          <v-alert
            v-if="errorText"
            type="error"
            variant="tonal"
            density="compact"
            class="mt-3 w-100 text-caption"
          >
            {{ errorText }}
          </v-alert>
        </div>
      </v-card-text>

      <v-divider />

      <v-card-actions class="px-4 py-3">
        <v-btn
          variant="tonal"
          color="primary"
          size="small"
          prepend-icon="mdi-refresh"
          :loading="loading"
          @click="generateQr"
        >
          {{ sessionId ? "刷新二维码" : "生成二维码" }}
        </v-btn>
        <v-spacer />
        <v-btn variant="text" size="small" @click="handleClose">
          {{ status === "confirmed" ? "完成" : "取消" }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../../api/http.js";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  api: { type: Object, required: true },
  accountId: { type: String, default: "" },
  accountName: { type: String, default: "" },
});

const emit = defineEmits(["update:modelValue", "success", "error"]);

const localName = ref("");
const loading = ref(false);
const sessionId = ref("");
const qrContent = ref("");
const qrImage = ref("");
const status = ref("idle");
const statusMessage = ref("");
const errorText = ref("");
const expiresAt = ref(0);
const nowSec = ref(Math.floor(Date.now() / 1000));

let pollTimer = null;
let countdownTimer = null;

const remainingSeconds = computed(() => {
  if (!expiresAt.value) return 0;
  return Math.max(0, expiresAt.value - nowSec.value);
});

const statusMeta = computed(() => {
  const map = {
    idle: { label: "准备就绪", color: "default", icon: "mdi-qrcode" },
    pending: { label: "请使用 115 App 扫描二维码", color: "info", icon: "mdi-cellphone-screenshot" },
    scanned: { label: "已扫码，请在手机端确认登录", color: "warning", icon: "mdi-account-check-outline" },
    confirmed: { label: "登录成功，凭据已安全保存", color: "success", icon: "mdi-check-circle-outline" },
    expired: { label: "二维码已过期，请刷新重试", color: "warning", icon: "mdi-clock-alert-outline" },
    canceled: { label: "已取消本次扫码登录", color: "default", icon: "mdi-cancel" },
    failed: { label: "扫码登录失败", color: "error", icon: "mdi-alert-circle-outline" },
  };
  return map[status.value] || map.idle;
});

function stopTimers() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (countdownTimer) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function normalizeQrImage(raw) {
  if (!raw) return "";
  if (raw.startsWith("data:image/")) return raw;
  return `data:image/png;base64,${raw}`;
}

async function generateQr() {
  stopTimers();
  loading.value = true;
  errorText.value = "";
  statusMessage.value = "";
  status.value = "idle";

  try {
    const client = createPanHubClient(props.api);
    const data = await client.post("auth/p115/qrcode", {
      account_id: props.accountId || null,
      name: props.accountName || localName.value.trim() || "115 网盘账号",
    });

    sessionId.value = data.session_id || "";
    qrContent.value = data.qr_content || "";
    qrImage.value = normalizeQrImage(data.qr_image_base64 || "");
    status.value = data.status || "pending";
    expiresAt.value = Number(data.expires_at || 0);
    nowSec.value = Math.floor(Date.now() / 1000);

    if (sessionId.value) {
      startPolling();
    }
  } catch (err) {
    status.value = "failed";
    errorText.value = extractErrorMessage(err, "获取二维码失败");
    emit("error", errorText.value);
  } finally {
    loading.value = false;
  }
}

function startPolling() {
  stopTimers();
  countdownTimer = setInterval(() => {
    nowSec.value = Math.floor(Date.now() / 1000);
    if (expiresAt.value && nowSec.value >= expiresAt.value && status.value === "pending") {
      status.value = "expired";
      stopTimers();
    }
  }, 1000);

  pollTimer = setInterval(async () => {
    if (!sessionId.value || !props.modelValue) {
      stopTimers();
      return;
    }
    try {
      const client = createPanHubClient(props.api);
      const data = await client.get(`auth/p115/qrcode/${encodeURIComponent(sessionId.value)}`);
      status.value = data.status || status.value;
      if (data.message) statusMessage.value = data.message;

      if (status.value === "confirmed") {
        stopTimers();
        emit("success", data);
      } else if (["expired", "canceled", "failed"].includes(status.value)) {
        stopTimers();
        if (status.value === "failed" && data.message) {
          errorText.value = data.message;
        }
      }
    } catch (err) {
      errorText.value = extractErrorMessage(err, "轮询扫码状态失败");
    }
  }, 2000);
}

async function cancelSessionIfNeeded() {
  if (!sessionId.value) return;
  if (status.value !== "pending" && status.value !== "scanned") return;
  const sid = sessionId.value;
  sessionId.value = "";
  try {
    const client = createPanHubClient(props.api);
    await client.post(`auth/p115/qrcode/${encodeURIComponent(sid)}/cancel`, {});
  } catch {
    // 忽略取消时的网络异常
  }
}

async function handleClose() {
  stopTimers();
  await cancelSessionIfNeeded();
  emit("update:modelValue", false);
}

function onDialogToggle(val) {
  if (!val) {
    handleClose();
  }
}

async function copyQrContent() {
  if (!qrContent.value || !navigator?.clipboard) return;
  try {
    await navigator.clipboard.writeText(qrContent.value);
    statusMessage.value = "已复制二维码内容";
  } catch {
    // ignore
  }
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      localName.value = props.accountName || "";
      generateQr();
    } else {
      stopTimers();
    }
  },
);

onUnmounted(() => {
  stopTimers();
});
</script>

<style scoped>
.qr-frame {
  width: 216px;
  height: 216px;
  background: rgba(var(--v-theme-surface-variant), 0.16);
}
.qr-image {
  width: 192px;
  height: 192px;
  object-fit: contain;
  border-radius: 6px;
  background: #ffffff;
  padding: 6px;
}
</style>

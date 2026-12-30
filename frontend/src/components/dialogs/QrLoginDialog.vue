<template>
  <v-dialog
    :model-value="modelValue"
    max-width="500"
    persistent
    @update:model-value="onDialogToggle"
  >
    <v-card rounded="lg" class="panhub-ui qr-dialog-card">
      <v-card-item class="py-3 px-5">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="34">
            <v-icon icon="mdi-qrcode-scan" size="18" />
          </v-avatar>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">
          115 网盘扫码登录
        </v-card-title>
        <v-card-subtitle class="text-caption">
          {{ accountId ? `重新授权账号：${accountName || accountId}` : "扫码确认后自动保存账号凭据" }}
        </v-card-subtitle>
        <template #append>
          <v-btn icon="mdi-close" variant="text" size="small" density="compact" @click="handleClose" />
        </template>
      </v-card-item>

      <v-divider />

      <v-card-text class="px-5 pt-4 pb-4">
        <!-- 简明 3 步提示 -->
        <div class="qr-steps mb-4">
          <div class="qr-step" :class="{ 'qr-step--active': currentStep >= 1 }">
            <span class="qr-step-num">1</span>
            <span>选终端</span>
          </div>
          <v-icon icon="mdi-chevron-right" size="16" class="text-medium-emphasis" />
          <div class="qr-step" :class="{ 'qr-step--active': currentStep >= 2 }">
            <span class="qr-step-num">2</span>
            <span>115 App 扫码</span>
          </div>
          <v-icon icon="mdi-chevron-right" size="16" class="text-medium-emphasis" />
          <div class="qr-step" :class="{ 'qr-step--active': currentStep >= 3 }">
            <span class="qr-step-num">3</span>
            <span>手机确认登录</span>
          </div>
        </div>

        <!-- 账号名与终端选择 -->
        <v-row dense class="mb-3">
          <v-col v-if="!accountId" cols="12">
            <v-text-field
              v-model="localName"
              label="账号备注名"
              placeholder="例如：115 主账号"
              :hint="qrDataUrl && status !== 'confirmed' ? '已有二维码时修改备注名需点击下方「刷新二维码」生效' : ''"
              :persistent-hint="Boolean(qrDataUrl && status !== 'confirmed')"
              density="compact"
              variant="outlined"
              hide-details="auto"
              :disabled="loading || status === 'confirmed'"
            />
          </v-col>
          <v-col cols="12">
            <v-select
              v-model="clientType"
              :items="P115_CLIENT_TYPE_OPTIONS"
              label="登录终端"
              density="compact"
              variant="outlined"
              hide-details="auto"
              :disabled="loading || status === 'confirmed'"
              @update:model-value="onClientTypeChange"
            />
          </v-col>
        </v-row>

        <!-- 高清纯白底二维码展示区（任何主题均强制纯白框 + 纯黑码） -->
        <div class="d-flex flex-column align-center justify-center py-2">
          <div class="qr-white-box">
            <div v-if="loading" class="qr-box-inner d-flex flex-column align-center justify-center">
              <v-progress-circular indeterminate color="primary" size="42" />
              <span class="qr-box-hint mt-3">正在生成高清二维码…</span>
            </div>

            <div v-else-if="qrDataUrl" class="qr-box-inner qr-img-wrapper">
              <img
                :src="qrDataUrl"
                alt="115 扫码登录二维码"
                class="qr-img"
              />

              <!-- 过期蒙层 -->
              <div v-if="status === 'expired'" class="qr-overlay">
                <v-icon icon="mdi-clock-alert-outline" size="36" color="warning" class="mb-2" />
                <div class="qr-overlay-title mb-3">二维码已过期</div>
                <v-btn
                  color="primary"
                  variant="flat"
                  size="small"
                  prepend-icon="mdi-refresh"
                  @click="generateQr"
                >
                  重新生成二维码
                </v-btn>
              </div>

              <!-- 登录成功蒙层 -->
              <div v-else-if="status === 'confirmed'" class="qr-overlay">
                <v-icon icon="mdi-check-circle" size="44" color="success" class="mb-2" />
                <div class="qr-overlay-title">登录成功</div>
              </div>
            </div>

            <div v-else class="qr-box-inner d-flex flex-column align-center justify-center text-center px-3">
              <v-icon icon="mdi-qrcode-remove" size="44" color="grey" class="mb-2" />
              <div class="qr-box-hint mb-3">二维码暂未生成</div>
              <v-btn
                color="primary"
                variant="flat"
                size="small"
                prepend-icon="mdi-refresh"
                @click="generateQr"
              >
                重新生成二维码
              </v-btn>
            </div>
          </div>

          <!-- 实时状态徽章 -->
          <v-chip
            :color="statusMeta.color"
            variant="tonal"
            size="small"
            class="mt-4 font-weight-medium"
            :prepend-icon="statusMeta.icon"
          >
            {{ statusBadgeText }}
          </v-chip>

          <v-alert
            v-if="errorText"
            type="error"
            variant="tonal"
            density="compact"
            class="mt-3 w-100 text-caption"
          >
            {{ errorText }}
          </v-alert>

          <!-- 轻量折叠兜底：查看/复制链接 -->
          <div v-if="qrContent" class="w-100 mt-3 text-center">
            <v-btn
              variant="text"
              size="x-small"
              color="medium-emphasis"
              :append-icon="showFallback ? 'mdi-chevron-up' : 'mdi-chevron-down'"
              @click="showFallback = !showFallback"
            >
              无法扫码？查看/复制链接
            </v-btn>
            <v-expand-transition>
              <div v-if="showFallback" class="qr-fallback-box mt-2 pa-2 rounded text-left">
                <div class="text-caption text-medium-emphasis text-break mb-2">
                  {{ qrContent }}
                </div>
                <v-btn
                  size="x-small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-content-copy"
                  @click="copyQrContent"
                >
                  {{ copied ? "已复制链接" : "复制扫码链接" }}
                </v-btn>
              </div>
            </v-expand-transition>
          </div>
        </div>
      </v-card-text>

      <v-divider />

      <v-card-actions class="px-4 py-2">
        <v-btn
          variant="tonal"
          color="primary"
          size="small"
          prepend-icon="mdi-refresh"
          :loading="loading"
          :disabled="status === 'confirmed'"
          @click="generateQr"
        >
          {{ status === "expired" ? "重新生成二维码" : "刷新二维码" }}
        </v-btn>
        <v-spacer />
        <v-btn
          :variant="status === 'confirmed' ? 'flat' : 'text'"
          :color="status === 'confirmed' ? 'primary' : undefined"
          size="small"
          @click="handleClose"
        >
          {{ status === "confirmed" ? "完成" : "取消" }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from "vue";
import QRCode from "qrcode";
import { createPanHubClient, extractErrorMessage } from "../../api/http.js";
import { P115_CLIENT_TYPE_OPTIONS } from "../../config/fields.js";
import { copyToClipboard } from "../../utils/clipboard.js";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  api: { type: Object, required: true },
  pluginId: { type: String, default: "PanHub" },
  accountId: { type: String, default: "" },
  accountName: { type: String, default: "" },
});

const emit = defineEmits(["update:modelValue", "success", "error"]);

const localName = ref("");
const clientType = ref("alipaymini");
const loading = ref(false);
const sessionId = ref("");
const qrContent = ref("");
const qrDataUrl = ref("");
const status = ref("idle");
const statusMessage = ref("");
const errorText = ref("");
const expiresAt = ref(0);
const nowSec = ref(Math.floor(Date.now() / 1000));
const showFallback = ref(false);
const copied = ref(false);

let pollTimer = null;
let countdownTimer = null;
let pollInFlight = false;

const isWaitingState = computed(() => status.value === "waiting" || status.value === "pending");

const remainingSeconds = computed(() => {
  if (!expiresAt.value) return 0;
  return Math.max(0, expiresAt.value - nowSec.value);
});

const currentStep = computed(() => {
  if (status.value === "confirmed") return 3;
  if (status.value === "scanned") return 3;
  if (isWaitingState.value && qrDataUrl.value) return 2;
  return 1;
});

const statusMeta = computed(() => {
  const map = {
    idle: { label: "准备就绪", color: "default", icon: "mdi-qrcode" },
    waiting: { label: "等待扫码", color: "info", icon: "mdi-cellphone-screenshot" },
    pending: { label: "等待扫码", color: "info", icon: "mdi-cellphone-screenshot" },
    scanned: { label: "已扫码，请在手机上确认", color: "warning", icon: "mdi-account-check-outline" },
    confirmed: { label: "登录成功，账号已保存", color: "success", icon: "mdi-check-circle-outline" },
    expired: { label: "二维码已过期", color: "warning", icon: "mdi-clock-alert-outline" },
    canceled: { label: "已取消本次扫码", color: "default", icon: "mdi-cancel" },
    error: { label: "扫码登录失败", color: "error", icon: "mdi-alert-circle-outline" },
    failed: { label: "扫码登录失败", color: "error", icon: "mdi-alert-circle-outline" },
  };
  return map[status.value] || map.idle;
});

const statusBadgeText = computed(() => {
  if (isWaitingState.value) {
    return remainingSeconds.value > 0
      ? `等待扫码 · 剩余 ${remainingSeconds.value} 秒`
      : "等待扫码";
  }
  if (status.value === "scanned") {
    return "已扫码，请在手机上确认";
  }
  if (status.value === "confirmed") {
    return "登录成功，账号已保存";
  }
  if (status.value === "expired") {
    return "二维码已过期";
  }
  return statusMessage.value || statusMeta.value.label;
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
  pollInFlight = false;
}

function normalizeQrImage(raw) {
  if (!raw) return "";
  if (raw.startsWith("data:image/")) return raw;
  return `data:image/png;base64,${raw}`;
}

async function renderQrImage(content, fallbackBase64) {
  if (content) {
    try {
      return await QRCode.toDataURL(content, {
        width: 260,
        margin: 4,
        color: { dark: "#000000", light: "#FFFFFF" },
        errorCorrectionLevel: "M",
      });
    } catch {
      // 渲染失败时回退后端提供的 base64 图片
    }
  }
  return normalizeQrImage(fallbackBase64 || "");
}

async function cancelSessionIfNeeded() {
  if (!sessionId.value) return;
  if (!isWaitingState.value && status.value !== "scanned") return;
  const sid = sessionId.value;
  sessionId.value = "";
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    await client.post(`auth/p115/qrcode/${encodeURIComponent(sid)}/cancel`, {});
  } catch {
    // 忽略取消时的网络异常
  }
}

async function generateQr() {
  stopTimers();
  await cancelSessionIfNeeded();

  loading.value = true;
  errorText.value = "";
  statusMessage.value = "";
  showFallback.value = false;
  copied.value = false;
  qrDataUrl.value = "";
  qrContent.value = "";
  status.value = "idle";

  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.generateP115Qr({
      account_id: props.accountId || "",
      name: props.accountName || localName.value.trim() || "115网盘",
      client_type: clientType.value || "alipaymini",
    });

    sessionId.value = data.session_id || "";
    qrContent.value = data.qr_content || "";
    qrDataUrl.value = await renderQrImage(qrContent.value, data.qr_image_base64 || "");
    status.value = data.status || "waiting";
    statusMessage.value = data.message || "";

    const now = Math.floor(Date.now() / 1000);
    nowSec.value = now;
    if (data.expires_at) {
      expiresAt.value = Number(data.expires_at);
    } else if (data.expires_in) {
      expiresAt.value = now + Number(data.expires_in);
    } else {
      expiresAt.value = now + 300;
    }

    if (sessionId.value) {
      startPolling();
    }
  } catch (err) {
    status.value = "error";
    errorText.value = extractErrorMessage(err, "获取二维码失败");
    emit("error", errorText.value);
  } finally {
    loading.value = false;
  }
}

function onClientTypeChange() {
  if (props.modelValue && status.value !== "confirmed") {
    generateQr();
  }
}

function startPolling() {
  stopTimers();
  countdownTimer = setInterval(() => {
    nowSec.value = Math.floor(Date.now() / 1000);
    if (expiresAt.value && nowSec.value >= expiresAt.value && (isWaitingState.value || status.value === "scanned")) {
      status.value = "expired";
      stopTimers();
    }
  }, 1000);

  pollTimer = setInterval(async () => {
    if (!sessionId.value || !props.modelValue) {
      stopTimers();
      return;
    }
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const client = createPanHubClient(props.api, props.pluginId);
      const data = await client.get(`auth/p115/qrcode/${encodeURIComponent(sessionId.value)}`);
      const nextStatus = data.status || status.value;
      status.value = nextStatus;
      if (data.message) statusMessage.value = data.message;
      if (data.expires_at) expiresAt.value = Number(data.expires_at);
      if (nextStatus !== "error" && nextStatus !== "failed") {
        errorText.value = "";
      }

      if (nextStatus === "confirmed") {
        stopTimers();
        emit("success", data);
      } else if (["expired", "canceled", "error", "failed"].includes(nextStatus)) {
        stopTimers();
        if ((nextStatus === "error" || nextStatus === "failed") && data.message) {
          errorText.value = data.message;
        }
      }
    } catch (err) {
      // 网络短暂波动不中断轮询，仅记录提示
      errorText.value = extractErrorMessage(err, "轮询扫码状态失败");
    } finally {
      pollInFlight = false;
    }
  }, 2000);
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
  if (!qrContent.value) return;
  const ok = await copyToClipboard(qrContent.value);
  if (ok) {
    copied.value = true;
    setTimeout(() => {
      copied.value = false;
    }, 2000);
  } else {
    errorText.value = "复制失败，请手动选中上方链接复制";
  }
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      localName.value = props.accountName || "";
      clientType.value = "alipaymini";
      generateQr();
    } else {
      stopTimers();
    }
  },
);

onUnmounted(() => {
  stopTimers();
  cancelSessionIfNeeded();
});
</script>

<style scoped>
.qr-dialog-card {
  border-radius: 12px;
}

.qr-steps {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.04);
  font-size: 0.85rem;
}

.qr-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: rgba(var(--v-theme-on-surface), 0.56);
  font-weight: 500;
}

.qr-step--active {
  color: rgb(var(--v-theme-on-surface));
  font-weight: 600;
}

.qr-step-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 700;
  background: rgba(var(--v-theme-on-surface), 0.12);
  color: rgb(var(--v-theme-on-surface));
}

.qr-step--active .qr-step-num {
  background: rgb(var(--v-theme-primary));
  color: #ffffff;
}

/* 强制纯白容器，深浅色主题下均保证 115 App 秒扫 */
.qr-white-box {
  background: #ffffff !important;
  padding: 18px;
  border-radius: 12px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.08);
  border: 1px solid rgba(0, 0, 0, 0.06);
}

.qr-box-inner {
  width: 228px;
  height: 228px;
  background: #ffffff !important;
}

.qr-box-hint {
  font-size: 0.84rem;
  color: #52525b;
}

.qr-img-wrapper {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
}

.qr-img {
  width: 228px;
  height: 228px;
  display: block;
  object-fit: contain;
  background: #ffffff !important;
  image-rendering: pixelated;
}

.qr-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background: rgba(255, 255, 255, 0.92);
  border-radius: 8px;
  text-align: center;
  padding: 12px;
}

.qr-overlay-title {
  font-size: 0.96rem;
  font-weight: 700;
  color: #18181b;
}

.qr-fallback-box {
  background: rgba(var(--v-theme-on-surface), 0.04);
  border: 1px dashed rgba(var(--v-border-color), var(--v-border-opacity));
}
</style>

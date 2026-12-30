<template>
  <div class="panhub-config">
    <v-card flat class="border rounded-lg">
      <!-- 顶部栏 -->
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="38">
            <v-icon icon="mdi-hub-outline" size="22" />
          </v-avatar>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">
          PanHub 插件配置
        </v-card-title>
        <v-card-subtitle class="text-caption">
          多网盘统一中枢 · STRM 同步 · 302 直链网关 · MediaWarp 托管
        </v-card-subtitle>
        <template #append>
          <div class="d-flex align-center ga-2">
            <v-btn
              v-if="showSwitch"
              variant="tonal"
              size="small"
              prepend-icon="mdi-view-dashboard-outline"
              @click="emit('switch')"
            >
              状态页
            </v-btn>
            <v-btn
              color="primary"
              variant="flat"
              size="small"
              prepend-icon="mdi-content-save-outline"
              :loading="saving"
              @click="handleSave"
            >
              保存配置
            </v-btn>
            <v-btn
              icon="mdi-close"
              variant="text"
              size="small"
              title="关闭"
              @click="emit('close')"
            />
          </div>
        </template>
      </v-card-item>

      <v-divider />

      <!-- 分组导航 -->
      <v-tabs
        v-model="activeTab"
        color="primary"
        density="comfortable"
        class="px-3"
        show-arrows
      >
        <v-tab value="accounts" prepend-icon="mdi-account-key-outline">
          基础与账号
        </v-tab>
        <v-tab value="strm" prepend-icon="mdi-folder-sync-outline">
          STRM 与同步
        </v-tab>
        <v-tab value="gateway" prepend-icon="mdi-link-variant">
          302 网关与刷新
        </v-tab>
        <v-tab value="mediawarp" prepend-icon="mdi-server-network">
          MediaWarp 托管
        </v-tab>
      </v-tabs>

      <v-divider />

      <v-card-text class="pa-4">
        <v-window v-model="activeTab">
          <!-- Tab 1: 基础开关与多网盘账号 -->
          <v-window-item value="accounts">
            <v-card variant="outlined" rounded="lg" class="mb-4">
              <v-card-text class="d-flex flex-wrap align-center justify-space-between ga-3 py-3">
                <div>
                  <div class="text-subtitle-2 font-weight-bold">启用 PanHub 插件</div>
                  <div class="text-caption text-medium-emphasis">
                    关闭后将暂停定时 STRM 同步、每日签到、生活事件监听与 302 网关服务
                  </div>
                </div>
                <v-switch
                  v-model="form.enabled"
                  color="primary"
                  hide-details
                  inset
                  :label="form.enabled ? '已启用' : '已停用'"
                />
              </v-card-text>
            </v-card>

            <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
              <div>
                <div class="text-subtitle-2 font-weight-bold">多网盘账号管理</div>
                <div class="text-caption text-medium-emphasis">
                  敏感 Cookie 仅在后端安全保存，前端仅展示脱敏凭据
                </div>
              </div>
              <div class="d-flex flex-wrap ga-2">
                <v-btn
                  size="small"
                  variant="tonal"
                  color="success"
                  prepend-icon="mdi-calendar-check-outline"
                  :loading="checkinLoading"
                  :disabled="!form.accounts.length"
                  @click="handleCheckin(null)"
                >
                  全部签到
                </v-btn>
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-qrcode-scan"
                  @click="openQrLogin(null)"
                >
                  115 扫码登录
                </v-btn>
                <v-btn
                  size="small"
                  variant="flat"
                  color="primary"
                  prepend-icon="mdi-plus"
                  @click="openAccountEditor(null)"
                >
                  新增账号
                </v-btn>
              </div>
            </div>

            <v-alert
              v-if="!form.accounts.length"
              type="info"
              variant="tonal"
              density="comfortable"
              class="mb-2"
            >
              尚未配置网盘账号。你可以点击「115 扫码登录」快速绑定，或点击「新增账号」手动导入 Cookie。
            </v-alert>

            <v-row v-else dense>
              <v-col
                v-for="(acc, idx) in form.accounts"
                :key="acc.id"
                cols="12"
                md="6"
              >
                <v-card variant="outlined" rounded="lg" class="h-100">
                  <v-card-item class="pb-2">
                    <template #prepend>
                      <v-avatar
                        :color="acc.enabled ? 'primary' : 'grey'"
                        variant="tonal"
                        size="36"
                      >
                        <v-icon icon="mdi-cloud-outline" size="20" />
                      </v-avatar>
                    </template>
                    <v-card-title class="text-subtitle-2 font-weight-bold d-flex align-center ga-2">
                      <span>{{ acc.name || "未命名账号" }}</span>
                      <v-chip size="x-small" variant="tonal" color="primary">
                        {{ providerLabel(acc.provider) }}
                      </v-chip>
                      <v-chip
                        v-if="remoteAccountInfo(acc.id)?.info?.vip"
                        size="x-small"
                        color="amber-darken-2"
                        variant="tonal"
                      >
                        VIP
                      </v-chip>
                    </v-card-title>
                    <v-card-subtitle class="text-caption">
                      {{ remoteAccountInfo(acc.id)?.info?.nickname || acc.id.slice(0, 8) }}
                    </v-card-subtitle>
                    <template #append>
                      <v-chip
                        size="x-small"
                        :color="authStatusColor(remoteAccountInfo(acc.id)?.auth_status)"
                        variant="tonal"
                      >
                        {{ authStatusLabel(remoteAccountInfo(acc.id)?.auth_status) }}
                      </v-chip>
                    </template>
                  </v-card-item>

                  <v-card-text class="pt-1 pb-2 text-caption">
                    <div class="d-flex align-center justify-space-between mb-1">
                      <span class="text-medium-emphasis">凭据状态：</span>
                      <span class="font-weight-medium text-truncate ml-2" style="max-width: 240px;">
                        {{ maskedCookieText(acc) }}
                      </span>
                    </div>
                    <div class="d-flex align-center justify-space-between mb-1">
                      <span class="text-medium-emphasis">每日签到：</span>
                      <span>
                        {{ acc.checkin?.enabled ? `已开启 (${acc.checkin?.cron || "10 8 * * *"})` : "未开启" }}
                      </span>
                    </div>
                    <div
                      v-if="remoteAccountInfo(acc.id)?.info?.space_total"
                      class="d-flex align-center justify-space-between"
                    >
                      <span class="text-medium-emphasis">网盘空间：</span>
                      <span>
                        {{ formatBytes(remoteAccountInfo(acc.id).info.space_used) }} /
                        {{ formatBytes(remoteAccountInfo(acc.id).info.space_total) }}
                      </span>
                    </div>
                  </v-card-text>

                  <v-divider />

                  <v-card-actions class="px-3 py-2 flex-wrap ga-1">
                    <v-btn
                      size="x-small"
                      variant="tonal"
                      color="primary"
                      prepend-icon="mdi-cookie-edit-outline"
                      @click="openCookieDialog(acc)"
                    >
                      导入 Cookie
                    </v-btn>
                    <v-btn
                      size="x-small"
                      variant="tonal"
                      prepend-icon="mdi-qrcode"
                      @click="openQrLogin(acc)"
                    >
                      扫码更新
                    </v-btn>
                    <v-btn
                      size="x-small"
                      variant="tonal"
                      color="success"
                      prepend-icon="mdi-calendar-check"
                      :loading="busyAccountId === acc.id"
                      @click="handleCheckin(acc.id)"
                    >
                      签到
                    </v-btn>
                    <v-spacer />
                    <v-btn
                      size="x-small"
                      icon="mdi-refresh"
                      variant="text"
                      title="刷新账号信息"
                      :loading="busyAccountId === acc.id"
                      @click="handleRefreshAccount(acc.id)"
                    />
                    <v-btn
                      size="x-small"
                      icon="mdi-pencil-outline"
                      variant="text"
                      title="编辑账号"
                      @click="openAccountEditor(idx)"
                    />
                    <v-btn
                      size="x-small"
                      icon="mdi-delete-outline"
                      variant="text"
                      color="error"
                      title="删除账号"
                      @click="handleRemoveAccount(idx, acc)"
                    />
                  </v-card-actions>
                </v-card>
              </v-col>
            </v-row>
          </v-window-item>

          <!-- Tab 2: STRM 同步与目录映射 -->
          <v-window-item value="strm">
            <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
              <div>
                <div class="text-subtitle-2 font-weight-bold">网盘目录 → 本地 STRM 映射</div>
                <div class="text-caption text-medium-emphasis">
                  支持多账号多目录映射，按媒体后缀自动过滤并生成 STRM 文件
                </div>
              </div>
              <v-btn
                size="small"
                color="primary"
                variant="flat"
                prepend-icon="mdi-plus"
                @click="addMapping"
              >
                新增目录映射
              </v-btn>
            </div>

            <v-alert
              type="warning"
              variant="tonal"
              density="compact"
              icon="mdi-shield-check-outline"
              class="mb-4 text-caption"
            >
              安全提示：开启「清理孤立 STRM」后，<strong>仅清理本插件管理的本地 STRM，绝不删除网盘文件</strong>。
            </v-alert>

            <v-alert
              v-if="!form.strm_mappings.length"
              type="info"
              variant="tonal"
              density="comfortable"
              class="mb-4"
            >
              尚未添加 STRM 目录映射，点击右上角「新增目录映射」开始配置。
            </v-alert>

            <v-card
              v-for="(mapping, idx) in form.strm_mappings"
              :key="mapping.id"
              variant="outlined"
              rounded="lg"
              class="mb-3"
            >
              <v-card-item class="py-2 px-3">
                <v-card-title class="text-subtitle-2 font-weight-bold d-flex align-center ga-2">
                  <span>映射 #{{ idx + 1 }}</span>
                  <v-chip size="x-small" :color="mapping.enabled ? 'success' : 'grey'" variant="tonal">
                    {{ mapping.enabled ? "已启用" : "已禁用" }}
                  </v-chip>
                </v-card-title>
                <template #append>
                  <div class="d-flex align-center ga-1">
                    <v-btn
                      size="x-small"
                      variant="tonal"
                      color="info"
                      prepend-icon="mdi-connection"
                      :loading="testingMappingId === mapping.id"
                      @click="testMapping(mapping)"
                    >
                      校验路径
                    </v-btn>
                    <v-switch
                      v-model="mapping.enabled"
                      color="primary"
                      density="compact"
                      hide-details
                      class="mx-2"
                    />
                    <v-btn
                      icon="mdi-delete-outline"
                      size="x-small"
                      variant="text"
                      color="error"
                      title="删除映射"
                      @click="removeMapping(idx)"
                    />
                  </div>
                </template>
              </v-card-item>
              <v-divider />
              <v-card-text class="pt-3 pb-2">
                <v-row dense>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="mapping.provider"
                      :items="PROVIDER_OPTIONS"
                      label="网盘类型"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="mapping.account_id"
                      :items="accountSelectOptions"
                      label="关联账号"
                      placeholder="请选择账号"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="mapping.media_type"
                      :items="MEDIA_TYPE_OPTIONS"
                      label="媒体类型"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="mapping.remote_path"
                      label="网盘源目录 (cloud_dir)"
                      placeholder="/影视/电影"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="mapping.local_path"
                      label="本地 STRM 目录 (local_strm_dir)"
                      placeholder="/media/strm/115/movies"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="mapping.url_mode"
                      :items="URL_MODE_OPTIONS"
                      label="STRM 链接模式"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="mapping.conflict"
                      :items="CONFLICT_OPTIONS"
                      label="文件冲突策略"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12">
                    <v-combobox
                      v-model="mapping.extensions"
                      :items="DEFAULT_MEDIA_EXTENSIONS"
                      label="允许的媒体文件后缀"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      hint="例如 .mkv、.mp4、.ts、.iso，输入后回车可添加"
                    />
                  </v-col>

                  <v-col cols="12" class="d-flex flex-wrap align-center ga-4 pt-1">
                    <v-checkbox
                      v-model="mapping.recursive"
                      label="递归扫描子目录"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                    <v-checkbox
                      v-model="mapping.cleanup_orphan"
                      label="清理孤立 STRM（仅清理本插件管理的本地 STRM，绝不删除网盘文件）"
                      density="compact"
                      hide-details
                      color="warning"
                    />
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>

            <!-- 同步调度与生活事件 -->
            <v-card variant="outlined" rounded="lg" class="mt-4">
              <v-card-title class="text-subtitle-2 font-weight-bold px-4 pt-3">
                同步调度与生活事件监听
              </v-card-title>
              <v-card-text class="pt-2">
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.gateway.public_base_url"
                      label="302 基准 URL (public_base_url)"
                      placeholder="例如：http://127.0.0.1:3000"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      hint="生成 gateway_302 模式 STRM 链接时使用的外部可达基址"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model="form.sync.cron"
                      label="全量同步 Cron"
                      placeholder="0 4 * * *"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model="form.sync.incremental_cron"
                      label="增量同步 Cron"
                      placeholder="*/30 * * * *"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.sync.concurrency"
                      label="并发任务数 (1-16)"
                      type="number"
                      min="1"
                      max="16"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.sync.timeout_seconds"
                      label="单次同步超时（秒）"
                      type="number"
                      min="30"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.sync.full_scan_interval_hours"
                      label="全量扫描间隔（小时）"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12">
                    <v-divider class="my-2" />
                  </v-col>

                  <v-col cols="12" sm="4" class="d-flex align-center">
                    <v-switch
                      v-model="form.life_events.enabled"
                      label="启用生活事件实时监听"
                      color="primary"
                      inset
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="5">
                    <v-select
                      v-model="form.life_events.watch_events"
                      :items="LIFE_EVENT_OPTIONS"
                      label="监听事件类型"
                      multiple
                      chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.life_events.enabled"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model.number="form.life_events.debounce_seconds"
                      label="事件防抖（秒）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.life_events.enabled"
                    />
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>
          </v-window-item>

          <!-- Tab 3: 302 网关与媒体库刷新 -->
          <v-window-item value="gateway">
            <v-card variant="outlined" rounded="lg" class="mb-4">
              <v-card-item class="py-2 px-4">
                <v-card-title class="text-subtitle-2 font-weight-bold">
                  302 直链签名网关
                </v-card-title>
                <template #append>
                  <v-switch
                    v-model="form.gateway.enabled"
                    color="primary"
                    inset
                    hide-details
                    :label="form.gateway.enabled ? '已启用' : '已关闭'"
                  />
                </template>
              </v-card-item>
              <v-divider />
              <v-card-text class="pt-3">
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.gateway.public_base_url"
                      label="网关公开基址 (public_base_url)"
                      placeholder="例如：https://media.example.com"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.gateway.sign_secret"
                      label="HMAC 签名密钥 (sign_secret)"
                      placeholder="留空时后端自动生成或保持原有密钥"
                      :type="showSignSecret ? 'text' : 'password'"
                      :append-inner-icon="showSignSecret ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="showSignSecret = !showSignSecret"
                    />
                  </v-col>

                  <v-col cols="12" sm="4">
                    <v-switch
                      v-model="form.gateway.sign_enabled"
                      label="强制 HMAC 签名校验"
                      color="primary"
                      density="compact"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.gateway.token_ttl_seconds"
                      label="签名 Token 有效期（秒）"
                      type="number"
                      min="30"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.gateway.link_cache_ttl_seconds"
                      label="直链缓存 TTL（秒）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.gateway.cache_max_entries"
                      label="最大缓存条数"
                      type="number"
                      min="100"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="8">
                    <v-text-field
                      v-model="form.gateway.user_agent"
                      label="默认请求 User-Agent（可选）"
                      placeholder="留空透传客户端 UA"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>

            <v-card variant="outlined" rounded="lg">
              <v-card-item class="py-2 px-4">
                <v-card-title class="text-subtitle-2 font-weight-bold">
                  Emby / 媒体库局部刷新
                </v-card-title>
                <template #append>
                  <div class="d-flex align-center ga-2">
                    <v-btn
                      size="x-small"
                      variant="tonal"
                      color="info"
                      prepend-icon="mdi-connection"
                      :loading="testingRefresh"
                      @click="testMediaRefresh"
                    >
                      测试连通性
                    </v-btn>
                    <v-switch
                      v-model="form.media_refresh.enabled"
                      color="primary"
                      inset
                      hide-details
                      :label="form.media_refresh.enabled ? '已启用' : '已关闭'"
                    />
                  </div>
                </template>
              </v-card-item>
              <v-divider />
              <v-card-text class="pt-3">
                <v-row dense>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="form.media_refresh.server_type"
                      :items="MEDIA_REFRESH_SERVER_OPTIONS"
                      label="媒体服务器类型"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="form.media_refresh.mode"
                      :items="MEDIA_REFRESH_MODE_OPTIONS"
                      label="刷新模式"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.media_refresh.debounce_seconds"
                      label="防抖延迟窗口（秒）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.media_refresh.webhook_url"
                      label="媒体服务器 / Webhook 地址"
                      placeholder="例如：http://emby:8096"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.media_refresh.api_key"
                      label="API Key（敏感，脱敏保存）"
                      placeholder="留空保持不变"
                      :type="showRefreshKey ? 'text' : 'password'"
                      :append-inner-icon="showRefreshKey ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="showRefreshKey = !showRefreshKey"
                    />
                  </v-col>

                  <v-col cols="12" sm="8">
                    <v-textarea
                      v-model="form.media_refresh.path_prefix_map"
                      label="可选路径前缀映射（每行一条：本地前缀 => 媒体库前缀，留空直接透传）"
                      placeholder="/media/strm/115 => /data/strm/115"
                      rows="2"
                      auto-grow
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.media_refresh.batch_size"
                      label="单批最大刷新路径数"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>
          </v-window-item>

          <!-- Tab 4: MediaWarp 托管配置 -->
          <v-window-item value="mediawarp">
            <v-card variant="outlined" rounded="lg">
              <v-card-item class="py-2 px-4">
                <v-card-title class="text-subtitle-2 font-weight-bold">
                  MediaWarp 托管与反代配置
                </v-card-title>
                <v-card-subtitle class="text-caption">
                  通过 YAML 配置模板与服务端协议互操作，不内嵌第三方源码
                </v-card-subtitle>
                <template #append>
                  <v-btn
                    size="small"
                    variant="tonal"
                    color="primary"
                    prepend-icon="mdi-file-check-outline"
                    :loading="applyingMediaWarp"
                    @click="applyMediaWarpConfig"
                  >
                    应用配置
                  </v-btn>
                </template>
              </v-card-item>
              <v-divider />
              <v-card-text class="pt-3">
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <v-switch
                      v-model="form.mediawarp.enabled"
                      label="启用 MediaWarp 集成"
                      color="primary"
                      inset
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-switch
                      v-model="form.mediawarp.managed"
                      label="由 PanHub 托管进程启停 (managed)"
                      color="primary"
                      inset
                      hide-details
                    />
                  </v-col>

                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.mediawarp.binary_path"
                      label="MediaWarp 二进制路径"
                      placeholder="/usr/local/bin/mediawarp"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.mediawarp.config_dir"
                      label="配置目录 (config_dir)"
                      placeholder="/config/panhub/mediawarp"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.mediawarp.overrides.server.port"
                      label="监听端口"
                      type="number"
                      min="1"
                      max="65535"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.mediawarp.base_url"
                      label="MediaWarp 管理地址"
                      placeholder="http://127.0.0.1:9099"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.mediawarp.overrides.proxy.emby_host"
                      label="Emby 反代上游地址"
                      placeholder="http://emby:8096"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>

                  <v-col cols="12">
                    <v-divider class="my-2" />
                    <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                      功能开关（写入 config.yaml overrides）
                    </div>
                  </v-col>

                  <v-col cols="12" sm="6" md="3">
                    <v-switch
                      v-model="form.mediawarp.overrides.proxy.enable"
                      label="启用 Emby 反代"
                      color="primary"
                      density="compact"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="6" md="3">
                    <v-switch
                      v-model="form.mediawarp.overrides.strm.enable"
                      label="302 直连开关"
                      color="primary"
                      density="compact"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="6" md="3">
                    <v-switch
                      v-model="form.mediawarp.overrides.custom.external_player"
                      label="外置播放器开关"
                      color="primary"
                      density="compact"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" sm="6" md="3">
                    <v-switch
                      v-model="form.mediawarp.overrides.custom.video_together"
                      label="Video Together 共同观影"
                      color="primary"
                      density="compact"
                      hide-details
                    />
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>
          </v-window-item>
        </v-window>
      </v-card-text>
    </v-card>

    <!-- 新增/编辑账号弹窗 -->
    <v-dialog v-model="accountDialog.open" max-width="480">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          {{ accountDialog.index === null ? "新增网盘账号" : "编辑网盘账号" }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pt-4">
          <v-row dense>
            <v-col cols="12" sm="6">
              <v-select
                v-model="accountDialog.draft.provider"
                :items="PROVIDER_OPTIONS"
                label="网盘类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="accountDialog.draft.name"
                label="账号名称"
                placeholder="例如：115 主账号"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12">
              <v-text-field
                v-model="accountDialog.draft.auth.user_agent"
                label="自定义 User-Agent（可选）"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-switch
                v-model="accountDialog.draft.enabled"
                label="启用此账号"
                color="primary"
                density="compact"
                hide-details
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-switch
                v-model="accountDialog.draft.checkin.enabled"
                label="开启每日签到"
                color="primary"
                density="compact"
                hide-details
              />
            </v-col>
            <v-col cols="12">
              <v-text-field
                v-model="accountDialog.draft.checkin.cron"
                label="签到 Cron 表达式"
                placeholder="10 8 * * *"
                density="compact"
                variant="outlined"
                hide-details="auto"
                :disabled="!accountDialog.draft.checkin.enabled"
              />
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="accountDialog.open = false">取消</v-btn>
          <v-btn color="primary" variant="flat" size="small" @click="confirmAccountEditor">确定</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Cookie 导入校验弹窗 -->
    <v-dialog v-model="cookieDialog.open" max-width="520">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          导入并校验 Cookie · {{ cookieDialog.accountName }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pt-4">
          <v-textarea
            v-model="cookieDialog.cookie"
            label="115 Cookie（包含 UID、CID、SEID 等字段）"
            placeholder="UID=...; CID=...; SEID=..."
            rows="3"
            variant="outlined"
            density="compact"
            hide-details="auto"
            class="mb-3"
          />
          <v-text-field
            v-model="cookieDialog.userAgent"
            label="关联 User-Agent（可选）"
            density="compact"
            variant="outlined"
            hide-details="auto"
          />
          <div class="text-caption text-medium-emphasis mt-2">
            Cookie 将直接提交至后端安全校验并持久化，提交后本弹窗自动清空内容。
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="cookieDialog.open = false">取消</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :loading="cookieDialog.submitting"
            :disabled="!cookieDialog.cookie.trim()"
            @click="submitCookie"
          >
            导入并校验
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- 115 扫码登录弹窗 -->
    <QrLoginDialog
      v-model="qrDialog.open"
      :api="api"
      :account-id="qrDialog.accountId"
      :account-name="qrDialog.accountName"
      @success="onQrSuccess"
      @error="(msg) => showError(msg)"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import {
  CONFLICT_OPTIONS,
  DEFAULT_MEDIA_EXTENSIONS,
  LIFE_EVENT_OPTIONS,
  MEDIA_REFRESH_MODE_OPTIONS,
  MEDIA_REFRESH_SERVER_OPTIONS,
  MEDIA_TYPE_OPTIONS,
  PROVIDER_OPTIONS,
  URL_MODE_OPTIONS,
  createDefaultAccount,
  createDefaultMapping,
  formatBytes,
  normalizeConfig,
} from "../config/fields.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSnackbar } from "../composables/useSnackbar.js";
import QrLoginDialog from "./dialogs/QrLoginDialog.vue";

const props = defineProps({
  api: { type: Object, required: true },
  initialConfig: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  sourcePluginId: { type: String, default: "" },
  showSwitch: { type: Boolean, default: true },
});

const emit = defineEmits(["save", "close", "switch", "layout"]);

const activeTab = ref("accounts");
const saving = ref(false);
const showSignSecret = ref(false);
const showRefreshKey = ref(false);
const testingMappingId = ref("");
const testingRefresh = ref(false);
const applyingMediaWarp = ref(false);

const form = reactive(normalizeConfig(props.initialConfig));
const { snackbar, success, error: showError, info } = useSnackbar();

const {
  accounts: remoteAccounts,
  busyAccountId,
  checkinLoading,
  fetchAccounts,
  importCookie,
  refreshAccount,
  deleteAccount,
  triggerCheckin,
} = useAccounts(() => props.api);

const accountDialog = reactive({
  open: false,
  index: null,
  draft: createDefaultAccount(),
});

const cookieDialog = reactive({
  open: false,
  accountId: "",
  accountName: "",
  cookie: "",
  userAgent: "",
  submitting: false,
});

const qrDialog = reactive({
  open: false,
  accountId: "",
  accountName: "",
});

const accountSelectOptions = computed(() =>
  form.accounts.map((acc) => ({
    title: `${acc.name || "未命名"} (${providerLabel(acc.provider)})`,
    value: acc.id,
  })),
);

function providerLabel(id) {
  return PROVIDER_OPTIONS.find((item) => item.value === id)?.title || id || "未知网盘";
}

function remoteAccountInfo(accountId) {
  return remoteAccounts.value.find((item) => item.id === accountId) || null;
}

function authStatusColor(status) {
  const map = { valid: "success", expired: "warning", error: "error" };
  return map[status] || "default";
}

function authStatusLabel(status) {
  const map = { valid: "有效", expired: "已过期", error: "异常", unknown: "未校验" };
  return map[status] || "未校验";
}

function maskedCookieText(acc) {
  const remote = remoteAccountInfo(acc.id);
  if (remote?.auth?.cookie_masked) return remote.auth.cookie_masked;
  if (remote?.auth?.configured) return "已配置（脱敏）";
  if (acc.auth?.cookie) return "已填写（保存后生效）";
  return "未配置";
}

function syncFromInitialConfig(cfg) {
  const merged = normalizeConfig(cfg);
  Object.keys(merged).forEach((key) => {
    form[key] = merged[key];
  });
}

function openAccountEditor(index) {
  accountDialog.index = index;
  if (index === null) {
    accountDialog.draft = createDefaultAccount();
  } else {
    const src = form.accounts[index];
    accountDialog.draft = {
      ...createDefaultAccount(),
      ...src,
      auth: { ...src.auth },
      checkin: { ...src.checkin },
    };
  }
  accountDialog.open = true;
}

function confirmAccountEditor() {
  if (!accountDialog.draft.name?.trim()) {
    showError("请输入账号名称");
    return;
  }
  const cloned = {
    ...accountDialog.draft,
    name: accountDialog.draft.name.trim(),
    auth: { ...accountDialog.draft.auth },
    checkin: { ...accountDialog.draft.checkin },
  };
  if (accountDialog.index === null) {
    form.accounts.push(cloned);
  } else {
    form.accounts.splice(accountDialog.index, 1, cloned);
  }
  accountDialog.open = false;
}

async function handleRemoveAccount(idx, acc) {
  form.accounts.splice(idx, 1);
  if (remoteAccountInfo(acc.id)) {
    try {
      await deleteAccount(acc.id);
      success(`已移除账号 ${acc.name}`);
    } catch (err) {
      showError(extractErrorMessage(err, "后端删除账号失败"));
    }
  }
}

function openCookieDialog(acc) {
  cookieDialog.accountId = acc.id;
  cookieDialog.accountName = acc.name;
  cookieDialog.cookie = "";
  cookieDialog.userAgent = acc.auth?.user_agent || "";
  cookieDialog.open = true;
}

async function submitCookie() {
  if (!cookieDialog.cookie.trim()) return;
  cookieDialog.submitting = true;
  try {
    const res = await importCookie(cookieDialog.accountId, {
      cookie: cookieDialog.cookie.trim(),
      user_agent: cookieDialog.userAgent.trim(),
      validate: true,
    });
    cookieDialog.cookie = "";
    cookieDialog.open = false;
    await fetchAccounts().catch(() => {});
    success(res?.message || "Cookie 导入并校验成功");
  } catch (err) {
    showError(extractErrorMessage(err, "Cookie 校验失败"));
  } finally {
    cookieDialog.submitting = false;
  }
}

function openQrLogin(acc) {
  qrDialog.accountId = acc?.id || "";
  qrDialog.accountName = acc?.name || "";
  qrDialog.open = true;
}

async function onQrSuccess(data) {
  success(data?.message || "115 扫码登录成功");
  const list = await fetchAccounts().catch(() => []);
  // 将新创建的远端账号同步到本地配置列表，便于直接建立 STRM 映射
  if (Array.isArray(list)) {
    list.forEach((remoteAcc) => {
      if (!form.accounts.some((a) => a.id === remoteAcc.id)) {
        form.accounts.push(
          createDefaultAccount({
            id: remoteAcc.id,
            provider: remoteAcc.provider || "p115",
            name: remoteAcc.name || remoteAcc.info?.nickname || "115 账号",
            enabled: remoteAcc.enabled ?? true,
            checkin: remoteAcc.checkin || { enabled: true, cron: "10 8 * * *" },
          }),
        );
      }
    });
  }
}

async function handleRefreshAccount(accountId) {
  try {
    await refreshAccount(accountId);
    success("账号状态已刷新");
  } catch (err) {
    showError(extractErrorMessage(err, "刷新账号失败"));
  }
}

async function handleCheckin(accountId) {
  try {
    const data = await triggerCheckin(accountId);
    const results = Array.isArray(data?.results) ? data.results : [];
    const okCount = results.filter((r) => r.success).length;
    if (results.length === 1) {
      const r = results[0];
      if (r.success) success(r.message || `签到成功 ${r.reward || ""}`);
      else showError(r.message || "签到失败");
    } else if (results.length > 1) {
      success(`已完成签到：成功 ${okCount}/${results.length}`);
    } else {
      info("签到请求已提交");
    }
  } catch (err) {
    showError(extractErrorMessage(err, "触发签到失败"));
  }
}

function addMapping() {
  const defaultAccountId = form.accounts[0]?.id || "";
  form.strm_mappings.push(createDefaultMapping(defaultAccountId));
}

function removeMapping(idx) {
  form.strm_mappings.splice(idx, 1);
}

async function testMapping(mapping) {
  testingMappingId.value = mapping.id;
  try {
    const client = createPanHubClient(props.api);
    const data = await client.post("strm/mappings/test", {
      mapping_id: mapping.id,
      account_id: mapping.account_id,
      provider: mapping.provider,
      remote_path: mapping.remote_path,
      local_path: mapping.local_path,
    });
    success(data?.message || "路径可达性与可写性校验通过");
  } catch (err) {
    showError(extractErrorMessage(err, "路径校验失败"));
  } finally {
    testingMappingId.value = "";
  }
}

async function testMediaRefresh() {
  testingRefresh.value = true;
  try {
    const client = createPanHubClient(props.api);
    const data = await client.post("media-refresh/test", {
      server_type: form.media_refresh.server_type,
      webhook_url: form.media_refresh.webhook_url,
      api_key: form.media_refresh.api_key || undefined,
    });
    success(data?.message || "媒体服务器连通性测试通过");
  } catch (err) {
    showError(extractErrorMessage(err, "连通性测试失败"));
  } finally {
    testingRefresh.value = false;
  }
}

async function applyMediaWarpConfig() {
  applyingMediaWarp.value = true;
  try {
    const client = createPanHubClient(props.api);
    const data = await client.post("mediawarp/config/apply", {
      overrides: form.mediawarp.overrides,
      write_file: true,
      restart: false,
    });
    success(
      data?.written
        ? `MediaWarp 配置已写入 (${String(data.config_hash || "").slice(0, 14)})`
        : "MediaWarp 配置已校验",
    );
  } catch (err) {
    showError(extractErrorMessage(err, "应用 MediaWarp 配置失败"));
  } finally {
    applyingMediaWarp.value = false;
  }
}

function buildSavePayload() {
  const payload = JSON.parse(JSON.stringify(form));
  // 脱敏保护：若前端未填写新密钥，不覆盖后端已有值
  if (payload.gateway?.sign_secret === "***") {
    payload.gateway.sign_secret = "";
  }
  if (payload.media_refresh?.api_key === "***") {
    payload.media_refresh.api_key = "";
  }
  return payload;
}

async function handleSave() {
  saving.value = true;
  try {
    const payload = buildSavePayload();
    emit("save", payload);
    success("配置已保存");
  } finally {
    saving.value = false;
  }
}

watch(
  () => props.initialConfig,
  (val) => {
    if (val && typeof val === "object") {
      syncFromInitialConfig(val);
    }
  },
  { deep: true },
);

onMounted(() => {
  emit("layout", { maxWidth: 1120 });
  fetchAccounts().catch(() => {});
});
</script>

<template>
  <v-card flat class="panhub-modal-shell panhub-ui ph-card">
    <!-- 统一固定高度顶栏（与 Page.vue 完全对齐） -->
    <div class="panhub-modal-header">
      <div class="d-flex align-center ga-3 ph-min-w-0">
        <v-avatar color="primary" variant="tonal" size="36">
          <v-icon icon="mdi-hub-outline" size="20" />
        </v-avatar>
        <div class="ph-min-w-0">
          <div class="d-flex align-center ga-2">
            <span class="ph-modal-title text-truncate">PanHub 插件配置</span>
            <v-chip
              size="x-small"
              density="compact"
              :color="form.enabled ? 'success' : 'warning'"
              variant="tonal"
            >
              {{ form.enabled ? "已启用" : "已停用" }}
            </v-chip>
          </div>
          <div class="ph-modal-subtitle text-truncate">
            网盘账号 · STRM 与刷新 · 302 与 MediaWarp · 搜索转存 · 榜单通知
          </div>
        </div>
      </div>

      <div class="d-flex align-center ga-2 flex-shrink-0">
        <v-btn
          v-if="showSwitch"
          variant="tonal"
          size="small"
          prepend-icon="mdi-view-dashboard-outline"
          @click="emit('switch')"
        >
          状态概览
        </v-btn>
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          density="compact"
          title="关闭"
          @click="emit('close')"
        />
      </div>
    </div>

    <!-- 固定高度分组 Tab 栏 -->
    <div class="panhub-modal-tabs">
      <v-tabs
        v-model="activeTab"
        color="primary"
        density="compact"
        class="px-2"
        show-arrows
      >
        <v-tab value="accounts" prepend-icon="mdi-account-key-outline">
          网盘账号
        </v-tab>
        <v-tab value="strm" prepend-icon="mdi-folder-sync-outline">
          STRM 与刷新
        </v-tab>
        <v-tab value="gateway" prepend-icon="mdi-link-variant">
          302 与 MediaWarp
        </v-tab>
        <v-tab value="search" prepend-icon="mdi-cloud-search-outline">
          搜索与转存
        </v-tab>
        <v-tab value="charts_notify" prepend-icon="mdi-movie-star-outline">
          榜单与通知
        </v-tab>
      </v-tabs>
    </div>

    <!-- 唯一内容滚动区 -->
    <div class="panhub-modal-body">
      <v-window v-model="activeTab" :touch="false">
        <!-- ==================== Tab 1: 网盘账号 ==================== -->
        <v-window-item value="accounts">
          <!-- 插件总开关 -->
          <div class="ph-section-card">
            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 PanHub 插件</div>
                <div class="ph-switch-row__desc">
                  关闭后将暂停定时 STRM 同步、每日签到、生活事件监听与 302 网关服务
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.enabled"
                  color="primary"
                  density="compact"
                  hide-details
                  inset
                />
              </div>
            </div>
          </div>

          <!-- 网盘账号列表 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <div>
                <span>网盘账号列表</span>
                <span class="ph-section-hint ml-2">推荐使用 115 扫码登录，凭据在后端脱敏保存</span>
              </div>
              <div class="d-flex flex-wrap ga-1">
                <v-btn
                  size="small"
                  color="primary"
                  variant="flat"
                  prepend-icon="mdi-qrcode-scan"
                  @click="openQrLogin(null)"
                >
                  115 扫码登录
                </v-btn>
                <v-btn
                  size="small"
                  color="primary"
                  variant="tonal"
                  prepend-icon="mdi-cookie-edit-outline"
                  @click="openQuickCookieImport"
                >
                  导入 Cookie
                </v-btn>
                <v-btn
                  size="small"
                  color="success"
                  variant="tonal"
                  prepend-icon="mdi-calendar-check-outline"
                  :loading="checkinLoading"
                  :disabled="!form.accounts.length"
                  @click="handleCheckin(null)"
                >
                  立即签到
                </v-btn>
                <v-btn
                  size="small"
                  variant="outlined"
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
              density="compact"
              rounded="lg"
              class="text-caption"
            >
              尚未绑定网盘账号。点击右上角「115 扫码登录」即可一秒绑定，或通过「导入 Cookie」手动配置。
            </v-alert>

            <v-row v-else dense>
              <v-col
                v-for="(acc, idx) in form.accounts"
                :key="acc.id"
                cols="12"
                md="6"
              >
                <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column ph-acc-card">
                  <div class="ph-acc-card__head">
                    <div class="d-flex align-center ga-2 ph-min-w-0">
                      <v-avatar
                        :color="acc.enabled ? 'primary' : 'grey'"
                        variant="tonal"
                        size="30"
                      >
                        <v-icon icon="mdi-cloud-outline" size="16" />
                      </v-avatar>
                      <div class="ph-min-w-0">
                        <div class="d-flex align-center ga-1 flex-wrap">
                          <span class="ph-acc-card__name text-truncate">{{ acc.name || "未命名账号" }}</span>
                          <v-chip size="x-small" density="compact" variant="tonal" color="primary">
                            {{ providerLabel(acc.provider) }}
                          </v-chip>
                          <v-chip
                            v-if="remoteAccountInfo(acc.id)?.info?.vip"
                            size="x-small"
                            density="compact"
                            color="amber-darken-2"
                            variant="tonal"
                          >
                            VIP
                          </v-chip>
                        </div>
                        <div class="ph-acc-card__sub text-truncate">
                          {{ remoteAccountInfo(acc.id)?.info?.nickname || acc.id.slice(0, 8) }}
                        </div>
                      </div>
                    </div>
                    <v-chip
                      size="x-small"
                      density="compact"
                      :color="authStatusColor(remoteAccountInfo(acc.id)?.auth_status)"
                      variant="tonal"
                      class="flex-shrink-0"
                    >
                      {{ authStatusLabel(remoteAccountInfo(acc.id)?.auth_status) }}
                    </v-chip>
                  </div>

                  <div class="ph-acc-card__body flex-grow-1">
                    <div class="ph-kv-row">
                      <span class="ph-kv-row__k">凭据状态</span>
                      <span class="ph-kv-row__v text-truncate">{{ maskedCookieText(acc) }}</span>
                    </div>
                    <div class="ph-kv-row">
                      <span class="ph-kv-row__k">每日签到</span>
                      <span class="ph-kv-row__v">
                        {{ acc.checkin?.enabled ? `开启 (${acc.checkin?.cron || "10 8 * * *"})` : "已关闭" }}
                      </span>
                    </div>
                    <div
                      v-if="remoteAccountInfo(acc.id)?.info?.space_total"
                      class="ph-kv-row"
                    >
                      <span class="ph-kv-row__k">空间用量</span>
                      <span class="ph-kv-row__v">
                        {{ formatBytes(remoteAccountInfo(acc.id).info.space_used) }} /
                        {{ formatBytes(remoteAccountInfo(acc.id).info.space_total) }}
                      </span>
                    </div>
                  </div>

                  <v-divider />

                  <div class="ph-acc-card__actions">
                    <div class="d-flex flex-wrap align-center ga-1">
                      <v-btn
                        size="x-small"
                        variant="tonal"
                        color="primary"
                        prepend-icon="mdi-qrcode"
                        @click="openQrLogin(acc)"
                      >
                        扫码重登
                      </v-btn>
                      <v-btn
                        size="x-small"
                        variant="tonal"
                        prepend-icon="mdi-cookie-edit-outline"
                        @click="openCookieDialog(acc)"
                      >
                        导入 Cookie
                      </v-btn>
                      <v-btn
                        size="x-small"
                        variant="tonal"
                        color="info"
                        prepend-icon="mdi-refresh"
                        :loading="busyAccountId === acc.id"
                        :disabled="!remoteAccountInfo(acc.id)"
                        :title="
                          remoteAccountInfo(acc.id)
                            ? '刷新账号状态与空间信息'
                            : '请先导入 Cookie、扫码登录或保存配置后再测试刷新'
                        "
                        @click="handleRefreshAccount(acc.id)"
                      >
                        测试刷新
                      </v-btn>
                    </div>
                    <div class="d-flex align-center">
                      <v-btn
                        size="x-small"
                        density="compact"
                        icon="mdi-pencil-outline"
                        variant="text"
                        title="编辑账号与签到计划"
                        @click="openAccountEditor(idx)"
                      />
                      <v-btn
                        size="x-small"
                        density="compact"
                        icon="mdi-delete-outline"
                        variant="text"
                        color="error"
                        title="删除账号"
                        @click="handleRemoveAccount(idx, acc)"
                      />
                    </div>
                  </div>
                </v-card>
              </v-col>
            </v-row>
          </div>
        </v-window-item>

        <!-- ==================== Tab 2: STRM 与刷新 ==================== -->
        <v-window-item value="strm">
          <!-- 核心开关分组 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>同步与媒体库刷新开关</span>
            </div>
            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 STRM 同步</div>
                <div class="ph-switch-row__desc">
                  {{
                    form.strm_mappings.length
                      ? `已启用 ${enabledMappingCount}/${form.strm_mappings.length} 条目录映射`
                      : "请先在下方添加目录映射"
                  }}
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  :model-value="anyMappingEnabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                  :disabled="!form.strm_mappings.length"
                  @update:model-value="toggleAllMappings"
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">115 生活事件实时增量</div>
                <div class="ph-switch-row__desc">网盘文件发生变动时自动触发增量 STRM 更新</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.life_events.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">同步后自动刷新媒体库</div>
                <div class="ph-switch-row__desc">通知 Emby / Jellyfin / Plex 扫描新增或变更的 STRM 路径</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.media_refresh.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>
          </div>

          <!-- 目录映射列表 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <div>
                <span>STRM 目录映射列表</span>
                <span class="ph-section-hint ml-2">可视化点选网盘与本地目录，无需手动输入路径</span>
              </div>
              <v-btn
                size="small"
                color="primary"
                variant="flat"
                prepend-icon="mdi-plus"
                @click="openMappingEditor(null)"
              >
                新增映射
              </v-btn>
            </div>

            <v-alert
              v-if="!form.strm_mappings.length"
              type="info"
              variant="tonal"
              density="compact"
              rounded="lg"
              class="text-caption"
            >
              尚未配置目录映射，点击右上角「新增映射」添加。
            </v-alert>

            <v-list v-else density="compact" class="pa-0 bg-transparent">
              <v-list-item
                v-for="(mapping, idx) in form.strm_mappings"
                :key="mapping.id"
                class="px-2 py-2 rounded-lg"
                :class="{ 'border-t': idx > 0 }"
              >
                <template #prepend>
                  <v-switch
                    v-model="mapping.enabled"
                    color="primary"
                    density="compact"
                    inset
                    hide-details
                    class="mr-2"
                  />
                </template>

                <v-list-item-title class="ph-mapping-title d-flex align-center ga-2 flex-wrap">
                  <span class="text-truncate">{{ mapping.remote_path || "/" }}</span>
                  <v-icon icon="mdi-arrow-right" size="14" class="text-medium-emphasis" />
                  <span class="text-truncate text-primary">{{ mapping.local_path || "未设置本地路径" }}</span>
                </v-list-item-title>

                <v-list-item-subtitle class="ph-mapping-sub mt-1 d-flex flex-wrap align-center ga-1">
                  <span>账号：{{ accountNameById(mapping.account_id) }}</span>
                  <v-chip size="x-small" density="compact" variant="tonal" color="info">
                    {{ mediaTypeLabel(mapping.media_type) }}
                  </v-chip>
                  <v-chip size="x-small" density="compact" variant="outlined">
                    {{ mapping.url_mode === "direct_302" ? "直链 302" : "网关签名 302" }}
                  </v-chip>
                  <v-chip
                    v-if="mapping.remote_cid || mapping.cloud_cid"
                    size="x-small"
                    density="compact"
                    variant="tonal"
                  >
                    CID: {{ mapping.remote_cid || mapping.cloud_cid }}
                  </v-chip>
                  <v-chip
                    v-if="mapping.cleanup_orphan"
                    size="x-small"
                    density="compact"
                    variant="tonal"
                    color="warning"
                  >
                    清理孤立 STRM
                  </v-chip>
                </v-list-item-subtitle>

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
                      测试
                    </v-btn>
                    <v-btn
                      size="x-small"
                      density="compact"
                      icon="mdi-pencil-outline"
                      variant="text"
                      title="编辑映射"
                      @click="openMappingEditor(idx)"
                    />
                    <v-btn
                      size="x-small"
                      density="compact"
                      icon="mdi-delete-outline"
                      variant="text"
                      color="error"
                      title="删除映射"
                      @click="removeMapping(idx)"
                    />
                  </div>
                </template>
              </v-list-item>
            </v-list>
          </div>

          <!-- 可折叠高级设置 -->
          <v-expansion-panels variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel>
              <v-expansion-panel-title class="ph-adv-title">
                <v-icon icon="mdi-tune-variant" size="16" class="mr-2 text-medium-emphasis" />
                高级设置（同步调度、并发重试、生活事件与媒体库刷新参数）
              </v-expansion-panel-title>
              <v-expansion-panel-text class="pt-3">
                <div class="ph-adv-group-label">同步调度与性能参数</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.sync.cron"
                      label="全量同步 Cron"
                      placeholder="0 4 * * *"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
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
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.sync.retry.max_attempts"
                      label="失败重试次数"
                      type="number"
                      min="0"
                      max="10"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.sync.retry.backoff_seconds"
                      label="重试退避间隔（秒）"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="8">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">扫描隐藏文件与目录</div>
                        <div class="ph-switch-row__desc">是否包含以点号开头的隐藏路径</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.sync.include_hidden"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">生活事件进阶参数</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="8">
                    <v-select
                      v-model="form.life_events.watch_events"
                      :items="LIFE_EVENT_OPTIONS"
                      label="监听事件类型"
                      multiple
                      chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.life_events.debounce_seconds"
                      label="事件防抖（秒）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="d-flex align-center justify-space-between mb-2">
                  <span class="ph-adv-group-label mb-0">
                    媒体库刷新详细配置 (Emby / Jellyfin / Plex / Webhook)
                  </span>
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
                </div>
                <div class="ph-section-hint mb-2">
                  留空媒体服务器 / Webhook 地址时，自动复用 MoviePilot 宿主 Emby 服务。
                </div>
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
                      label="刷新防抖（秒）"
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
                      label="API Key（敏感）"
                      :placeholder="secretPlaceholder('media_refresh_api_key', form.media_refresh.api_key)"
                      :type="showRefreshKey ? 'text' : 'password'"
                      :append-inner-icon="showRefreshKey ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="showRefreshKey = !showRefreshKey"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.media_refresh.batch_size"
                      label="单批最大路径数"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-combobox
                      v-model="form.media_refresh.libraries"
                      label="限定媒体库 ID / 名称"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-combobox
                      v-model="form.media_refresh.roots"
                      label="限定刷新根目录"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12">
                    <v-textarea
                      v-model="form.media_refresh.path_prefix_map"
                      label="路径前缀映射（每行一条：本地前缀 => 媒体库前缀）"
                      placeholder="/media/strm/115 => /data/strm/115"
                      rows="2"
                      auto-grow
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </v-window-item>

        <!-- ==================== Tab 3: 302 与 MediaWarp ==================== -->
        <v-window-item value="gateway">
          <!-- 核心区：302 网关 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>302 直链签名网关</span>
            </div>

            <div class="ph-switch-row mb-2">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 302 直链网关</div>
                <div class="ph-switch-row__desc">
                  为 STRM 文件提供高性能 302 重定向直链，不消耗服务器带宽
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.gateway.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <v-text-field
              v-model="form.gateway.public_base_url"
              label="公网 / 外部访问地址 (public_base_url)"
              placeholder="例如：https://media.example.com"
              hint="写入 STRM 文件中的 302 跳转基址，确保播放器可访问"
              persistent-hint
              density="compact"
              variant="outlined"
              hide-details="auto"
            />
          </div>

          <!-- 核心区：MediaWarp 内置托管 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>MediaWarp 内置托管与增强</span>
              <v-btn
                size="x-small"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-content-save-cog-outline"
                :loading="applyingMediaWarp"
                :disabled="!form.mediawarp.enabled"
                @click="applyMediaWarpConfig"
              >
                应用配置
              </v-btn>
            </div>

            <div class="ph-switch-row mb-2">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 MediaWarp 内置托管</div>
                <div class="ph-switch-row__desc">
                  由 PanHub 自动生成 config.yaml 并守护进程，健康检查自动探测本机
                  <code>127.0.0.1:{{ mediaWarpListenPort }}</code>
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.mediawarp.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <!-- MoviePilot 宿主 Emby 复用状态条 -->
            <div
              class="ph-readonly-notice mb-2"
              :title="embyNoticeTooltip"
            >
              <span class="ph-readonly-notice__dot" :class="embyNoticeDotClass" />
              <span class="ph-readonly-notice__text">{{ embyNoticeText }}</span>
              <v-chip
                size="x-small"
                density="compact"
                :color="embyNoticeChipColor"
                variant="tonal"
                class="flex-shrink-0"
              >
                {{ embyNoticeChipLabel }}
              </v-chip>
              <v-btn
                icon="mdi-refresh"
                variant="text"
                size="x-small"
                density="compact"
                :loading="loadingHostEmby"
                title="刷新 MoviePilot 宿主 Emby 列表"
                @click="refreshHostEmby"
              />
            </div>

            <!-- 宿主 Emby 实例选择器（非自定义覆盖且存在已启用宿主实例时显示） -->
            <v-row
              v-if="!form.mediawarp.use_custom_emby && enabledHostEmbyServers.length > 0"
              dense
              class="mb-2"
            >
              <v-col cols="12">
                <v-select
                  v-model="form.mediawarp.emby_server_name"
                  :items="hostEmbySelectOptions"
                  item-title="title"
                  item-value="value"
                  label="复用 MoviePilot 宿主 Emby 实例"
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                  :disabled="!form.mediawarp.enabled"
                >
                  <template #item="{ props: itemProps, item }">
                    <v-list-item
                      v-bind="itemProps"
                      :subtitle="item.raw.subtitle || undefined"
                    />
                  </template>
                </v-select>
              </v-col>
            </v-row>

            <!-- 可折叠/可选的自定义 Emby 覆盖入口 -->
            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">自定义 Emby 覆盖</div>
                <div class="ph-switch-row__desc">
                  默认自动复用 MoviePilot 宿主 Emby；仅在需要单独指定地址或密钥时开启
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.mediawarp.use_custom_emby"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                  :disabled="!form.mediawarp.enabled"
                />
              </div>
            </div>

            <v-expand-transition>
              <div v-if="form.mediawarp.use_custom_emby" class="pt-2 pb-1">
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.mediawarp.emby_host"
                      label="自定义 Emby 地址 (emby_host)"
                      placeholder="例如：http://emby:8096"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.mediawarp.enabled"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.mediawarp.emby_api_key"
                      label="自定义 Emby API Key（敏感）"
                      :placeholder="mediaWarpEmbyKeyPlaceholder"
                      :type="secretVisible.mediawarp_emby_api_key ? 'text' : 'password'"
                      :append-inner-icon="
                        secretVisible.mediawarp_emby_api_key
                          ? 'mdi-eye-off-outline'
                          : 'mdi-eye-outline'
                      "
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.mediawarp.enabled"
                      @click:append-inner="
                        secretVisible.mediawarp_emby_api_key = !secretVisible.mediawarp_emby_api_key
                      "
                    />
                  </v-col>
                </v-row>
              </div>
            </v-expand-transition>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">外置播放器增强</div>
                <div class="ph-switch-row__desc">在 Emby 播放页注入 Infuse / PotPlayer / IINA 等外置唤起入口</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.mediawarp.overrides.custom.external_player"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                  :disabled="!form.mediawarp.enabled"
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">共同观影 (VideoTogether)</div>
                <div class="ph-switch-row__desc">在 Emby 网页端启用多人同步观影插件支持</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.mediawarp.overrides.custom.video_together"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                  :disabled="!form.mediawarp.enabled"
                />
              </div>
            </div>
          </div>

          <!-- 可折叠高级设置 -->
          <v-expansion-panels variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel>
              <v-expansion-panel-title class="ph-adv-title">
                <v-icon icon="mdi-tune-variant" size="16" class="mr-2 text-medium-emphasis" />
                高级设置（签名密钥、缓存 TTL、CIDR/UA 及 MediaWarp 目录与覆写参数）
              </v-expansion-panel-title>
              <v-expansion-panel-text class="pt-3">
                <div class="ph-adv-group-label">302 网关安全与缓存参数</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.gateway.sign_secret"
                      label="HMAC 签名密钥 (sign_secret)"
                      :placeholder="secretPlaceholder('gateway_sign_secret', form.gateway.sign_secret)"
                      :type="showSignSecret ? 'text' : 'password'"
                      :append-inner-icon="showSignSecret ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="showSignSecret = !showSignSecret"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">强制 HMAC 签名校验</div>
                        <div class="ph-switch-row__desc">防止未授权客户端直接请求 302 跳转接口</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.gateway.sign_enabled"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.gateway.token_ttl_seconds"
                      label="Token 有效期（秒）"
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
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.gateway.user_agent"
                      label="默认请求 User-Agent（可选）"
                      placeholder="留空透传客户端 UA"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="form.gateway.allowed_client_cidrs"
                      label="允许访问的客户端 CIDR 白名单"
                      placeholder="留空不限制，例如 192.0.2.0/24"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">MediaWarp 目录、二进制与高级覆写</div>
                <v-row dense>
                  <v-col cols="12">
                    <div class="ph-field-label">MediaWarp 配置目录 (config_dir)</div>
                    <div
                      class="ph-dir-picker-field"
                      :class="{ 'ph-dir-picker-field--empty': !form.mediawarp.config_dir }"
                    >
                      <v-icon
                        icon="mdi-folder-cog-outline"
                        size="16"
                        class="ph-dir-picker-field__icon"
                      />
                      <span
                        class="ph-dir-picker-field__path"
                        :title="form.mediawarp.config_dir || '未选择本地配置目录'"
                      >
                        {{ form.mediawarp.config_dir || "未选择本地配置目录（默认 /config/mediawarp）" }}
                      </span>
                      <div class="ph-dir-picker-field__actions">
                        <v-btn
                          v-if="form.mediawarp.config_dir"
                          icon="mdi-close-circle-outline"
                          variant="text"
                          size="x-small"
                          density="compact"
                          title="清空目录"
                          @click="form.mediawarp.config_dir = ''"
                        />
                        <v-btn
                          size="x-small"
                          color="primary"
                          variant="tonal"
                          prepend-icon="mdi-folder-search-outline"
                          @click="openDirPicker('mediawarp_config_dir')"
                        >
                          选择目录
                        </v-btn>
                      </div>
                    </div>
                  </v-col>

                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.mediawarp.binary_path"
                      label="二进制路径 (binary_path)"
                      placeholder="/usr/local/bin/mediawarp"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.mediawarp.template"
                      label="配置模板文件名"
                      placeholder="config.yaml"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.mediawarp.listen_port"
                      label="本机监听端口 (listen_port)"
                      type="number"
                      min="1"
                      max="65535"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">启用反代转发 (proxy.enable)</div>
                        <div class="ph-switch-row__desc">由 MediaWarp 反向代理上游媒体服务器</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.mediawarp.overrides.proxy.enable"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">启用 STRM 直链拦截 (strm.enable)</div>
                        <div class="ph-switch-row__desc">拦截 Emby STRM 播放请求并返回 302 直链</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.mediawarp.overrides.strm.enable"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                </v-row>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </v-window-item>

        <!-- ==================== Tab 4: 搜索与转存 ==================== -->
        <v-window-item value="search">
          <!-- 核心区：搜索源 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>网盘搜索源</span>
            </div>

            <div class="ph-switch-row mb-2">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 PanSou 聚合搜索</div>
                <div class="ph-switch-row__desc">对接自建 PanSou 服务实现多渠道网盘资源检索</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.search.pansou_enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <v-text-field
              v-model="form.search.pansou_url"
              label="PanSou 服务地址"
              placeholder="例如：http://127.0.0.1:8888"
              density="compact"
              variant="outlined"
              hide-details="auto"
              class="mb-3"
              :disabled="!form.search.pansou_enabled"
            />

            <v-divider class="my-2" />

            <div class="ph-switch-row mb-2">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用 Telegram 公开频道搜索</div>
                <div class="ph-switch-row__desc">抓取指定公开频道中的网盘分享链接</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.search.tg_enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <v-combobox
              v-model="form.search.tg_channels"
              label="Telegram 公开频道列表"
              placeholder="输入频道用户名（如 tgxzy）后按回车添加"
              multiple
              chips
              closable-chips
              density="compact"
              variant="outlined"
              hide-details="auto"
              :disabled="!form.search.tg_enabled"
            />
          </div>

          <!-- 核心区：默认转存目标（可视化目录选择器） -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>默认转存目标</span>
              <span class="ph-section-hint">点击「选择目录」可直接浏览并选定网盘目标文件夹</span>
            </div>

            <v-row dense>
              <v-col cols="12" sm="6">
                <v-select
                  v-model="form.transfer.default_account_id"
                  :items="accountSelectOptions"
                  label="默认转存网盘账号"
                  placeholder="留空自动使用首个有效账号"
                  clearable
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                />
              </v-col>

              <v-col cols="12" sm="6">
                <div class="ph-field-label">通用默认转存目录</div>
                <div
                  class="ph-dir-picker-field"
                  :class="{ 'ph-dir-picker-field--empty': !form.transfer.default_target_path }"
                >
                  <v-icon icon="mdi-cloud-outline" size="16" class="ph-dir-picker-field__icon" />
                  <span
                    class="ph-dir-picker-field__path"
                    :title="form.transfer.default_target_path || '/'"
                  >
                    {{ form.transfer.default_target_path || "未选择（默认根目录 /）" }}
                  </span>
                  <span
                    v-if="form.transfer.default_target_cid"
                    class="ph-dir-picker-field__meta"
                  >
                    CID: {{ form.transfer.default_target_cid }}
                  </span>
                  <div class="ph-dir-picker-field__actions">
                    <v-btn
                      v-if="form.transfer.default_target_path && form.transfer.default_target_path !== '/'"
                      icon="mdi-close-circle-outline"
                      variant="text"
                      size="x-small"
                      density="compact"
                      title="重置为根目录"
                      @click="clearTransferDir('default')"
                    />
                    <v-btn
                      size="x-small"
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-folder-search-outline"
                      @click="openDirPicker('transfer_default')"
                    >
                      选择目录
                    </v-btn>
                  </div>
                </div>
              </v-col>

              <v-col cols="12" sm="6">
                <div class="ph-field-label">电影默认转存目录</div>
                <div
                  class="ph-dir-picker-field"
                  :class="{ 'ph-dir-picker-field--empty': !form.transfer.movie_target_path }"
                >
                  <v-icon icon="mdi-movie-open-outline" size="16" class="ph-dir-picker-field__icon" />
                  <span
                    class="ph-dir-picker-field__path"
                    :title="form.transfer.movie_target_path || '未选择电影默认目录'"
                  >
                    {{ form.transfer.movie_target_path || "未选择（留空则回退至通用目录）" }}
                  </span>
                  <span
                    v-if="form.transfer.movie_target_cid"
                    class="ph-dir-picker-field__meta"
                  >
                    CID: {{ form.transfer.movie_target_cid }}
                  </span>
                  <div class="ph-dir-picker-field__actions">
                    <v-btn
                      v-if="form.transfer.movie_target_path"
                      icon="mdi-close-circle-outline"
                      variant="text"
                      size="x-small"
                      density="compact"
                      title="清空电影目录"
                      @click="clearTransferDir('movie')"
                    />
                    <v-btn
                      size="x-small"
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-folder-search-outline"
                      @click="openDirPicker('transfer_movie')"
                    >
                      选择目录
                    </v-btn>
                  </div>
                </div>
              </v-col>

              <v-col cols="12" sm="6">
                <div class="ph-field-label">剧集默认转存目录</div>
                <div
                  class="ph-dir-picker-field"
                  :class="{ 'ph-dir-picker-field--empty': !form.transfer.tv_target_path }"
                >
                  <v-icon icon="mdi-television-classic" size="16" class="ph-dir-picker-field__icon" />
                  <span
                    class="ph-dir-picker-field__path"
                    :title="form.transfer.tv_target_path || '未选择剧集默认目录'"
                  >
                    {{ form.transfer.tv_target_path || "未选择（留空则回退至通用目录）" }}
                  </span>
                  <span
                    v-if="form.transfer.tv_target_cid"
                    class="ph-dir-picker-field__meta"
                  >
                    CID: {{ form.transfer.tv_target_cid }}
                  </span>
                  <div class="ph-dir-picker-field__actions">
                    <v-btn
                      v-if="form.transfer.tv_target_path"
                      icon="mdi-close-circle-outline"
                      variant="text"
                      size="x-small"
                      density="compact"
                      title="清空剧集目录"
                      @click="clearTransferDir('tv')"
                    />
                    <v-btn
                      size="x-small"
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-folder-search-outline"
                      @click="openDirPicker('transfer_tv')"
                    >
                      选择目录
                    </v-btn>
                  </div>
                </div>
              </v-col>
            </v-row>
          </div>

          <!-- 可折叠高级设置 -->
          <v-expansion-panels variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel>
              <v-expansion-panel-title class="ph-adv-title">
                <v-icon icon="mdi-tune-variant" size="16" class="mr-2 text-medium-emphasis" />
                高级设置（PanSou 认证/过滤、TG 抓取频率、搜索缓存与转存策略）
              </v-expansion-panel-title>
              <v-expansion-panel-text class="pt-3">
                <div class="ph-adv-group-label">PanSou 认证与过滤参数</div>
                <v-row dense class="mb-3">
                  <v-col cols="12">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">启用 PanSou 鉴权</div>
                        <div class="ph-switch-row__desc">当 PanSou 开启账号密码认证时启用</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.search.pansou_auth_enabled"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.search.pansou_username"
                      label="PanSou 用户名"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.search.pansou_auth_enabled"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.search.pansou_password"
                      label="PanSou 密码（敏感）"
                      :placeholder="secretPlaceholder('pansou_password', form.search.pansou_password)"
                      :type="secretVisible.pansou_password ? 'text' : 'password'"
                      :append-inner-icon="secretVisible.pansou_password ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.search.pansou_auth_enabled"
                      @click:append-inner="secretVisible.pansou_password = !secretVisible.pansou_password"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.search.pansou_token"
                      label="PanSou Bearer Token（敏感）"
                      :placeholder="secretPlaceholder('pansou_token', form.search.pansou_token)"
                      :type="secretVisible.pansou_token ? 'text' : 'password'"
                      :append-inner-icon="secretVisible.pansou_token ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="secretVisible.pansou_token = !secretVisible.pansou_token"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="form.search.pansou_cloud_types"
                      :items="CLOUD_TYPE_OPTIONS"
                      label="PanSou 云盘类型过滤"
                      multiple
                      chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="form.search.pansou_channels"
                      label="限定 PanSou 频道"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="form.search.pansou_plugins"
                      label="限定 PanSou 插件"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="form.search.pansou_filter_include"
                      label="标题必须包含关键词"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="form.search.pansou_filter_exclude"
                      label="标题排除关键词"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.pansou_result_limit"
                      label="PanSou 单次结果上限"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.pansou_timeout_seconds"
                      label="PanSou 请求超时（秒）"
                      type="number"
                      min="5"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">实时刷新</div>
                        <div class="ph-switch-row__desc">忽略 PanSou 缓存</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.search.pansou_refresh"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-textarea
                      v-model="jsonDrafts.pansou_headers"
                      label="自定义请求头 JSON (pansou_headers)"
                      rows="2"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-textarea
                      v-model="jsonDrafts.pansou_extra_params"
                      label="附加请求参数 JSON (pansou_extra_params)"
                      rows="2"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">Telegram 抓取、搜索缓存与代理</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.tg_max_messages"
                      label="每频道最大抓取条数"
                      type="number"
                      min="5"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.tg_request_interval"
                      label="频道请求间隔（秒）"
                      type="number"
                      step="0.2"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.tg_timeout_seconds"
                      label="TG 请求超时（秒）"
                      type="number"
                      min="5"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.cache_ttl_seconds"
                      label="搜索缓存 TTL（秒）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.search.max_results"
                      label="单次搜索最大合并结果数"
                      type="number"
                      min="10"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.search.http_proxy"
                      label="搜索独立 HTTP 代理（可选）"
                      placeholder="http://127.0.0.1:7890"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">转存执行策略</div>
                <v-row dense>
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="form.transfer.conflict_policy"
                      :items="TRANSFER_CONFLICT_OPTIONS"
                      label="重名冲突策略"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.transfer.max_concurrent"
                      label="最大并发转存数"
                      type="number"
                      min="1"
                      max="8"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.transfer.timeout_seconds"
                      label="单次转存超时（秒）"
                      type="number"
                      min="15"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">启用转存功能</div>
                        <div class="ph-switch-row__desc">允许一键转存与订阅自动转存</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.enabled"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">按资源标题自动建子目录</div>
                        <div class="ph-switch-row__desc">在目标目录下按资源名创建独立文件夹</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.create_subdir"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">跳过已存在文件</div>
                        <div class="ph-switch-row__desc">检测到重复文件时自动跳过</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.skip_existing"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">转存后自动触发 STRM 同步</div>
                        <div class="ph-switch-row__desc">转存完成立即执行一轮增量 STRM 同步</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.auto_strm_sync"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">转存完成后发送通知</div>
                        <div class="ph-switch-row__desc">通过通知通道推送转存结果</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.notify"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                </v-row>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </v-window-item>

        <!-- ==================== Tab 5: 榜单与通知 ==================== -->
        <v-window-item value="charts_notify">
          <!-- 核心区：TMDB 宿主复用状态 + 定时同步开关 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>影视榜单与追更核心设置</span>
            </div>

            <!-- 只读 TMDB 宿主复用状态条（已移除独立 API Key / Bearer Token 配置） -->
            <div
              class="ph-readonly-notice mb-2"
              :title="tmdbNoticeTooltip"
            >
              <span class="ph-readonly-notice__dot" :class="tmdbNoticeDotClass" />
              <span class="ph-readonly-notice__text">{{ tmdbNoticeText }}</span>
              <v-chip
                size="x-small"
                density="compact"
                :color="tmdbNoticeChipColor"
                variant="tonal"
                class="flex-shrink-0"
              >
                {{ tmdbNoticeChipLabel }}
              </v-chip>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">榜单定时同步</div>
                <div class="ph-switch-row__desc">按计划自动拉取并同步已启用的影视榜单订阅</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.charts.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">追更定时检查</div>
                <div class="ph-switch-row__desc">定时搜索追更订阅并自动转存最新资源</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.subscriptions.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>
          </div>

          <!-- 核心区：消息通知 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <span>消息通知</span>
            </div>

            <div class="ph-switch-row mb-2">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用消息通知</div>
                <div class="ph-switch-row__desc">
                  通过 MoviePilot 宿主消息通道推送签到、转存与订阅命中提醒
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.notify.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <v-select
              v-model="form.notify.mtype"
              :items="NOTIFY_MTYPE_OPTIONS"
              label="通知消息渠道分类"
              density="compact"
              variant="outlined"
              hide-details="auto"
              :disabled="!form.notify.enabled"
            />
          </div>

          <!-- 可折叠高级设置 -->
          <v-expansion-panels variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel>
              <v-expansion-panel-title class="ph-adv-title">
                <v-icon icon="mdi-tune-variant" size="16" class="mr-2 text-medium-emphasis" />
                高级设置（TMDB/豆瓣进阶参数、榜单过滤默认值、追更与 Webhook）
              </v-expansion-panel-title>
              <v-expansion-panel-text class="pt-3">
                <div class="ph-adv-group-label">TMDB / 豆瓣与榜单同步进阶</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.charts.cron"
                      label="榜单同步 Cron"
                      placeholder="0 8 * * *"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.charts.tmdb_language"
                      label="TMDB 语言"
                      placeholder="zh-CN"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.charts.tmdb_region"
                      label="TMDB 地区"
                      placeholder="CN"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.charts.tmdb_api_base"
                      label="自定义 TMDB API Base"
                      placeholder="https://api.themoviedb.org/3"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="form.charts.douban_mode"
                      :items="DOUBAN_MODE_OPTIONS"
                      label="豆瓣接口模式"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.charts.douban_frodo_api_key"
                      label="豆瓣 Frodo API Key（敏感）"
                      :placeholder="secretPlaceholder('douban_frodo_api_key', form.charts.douban_frodo_api_key)"
                      :type="secretVisible.douban_frodo_api_key ? 'text' : 'password'"
                      :append-inner-icon="secretVisible.douban_frodo_api_key ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="secretVisible.douban_frodo_api_key = !secretVisible.douban_frodo_api_key"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.charts.douban_rsshub_base"
                      label="自定义 RSSHub 地址（可选）"
                      placeholder="https://rsshub.app"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.charts.http_proxy"
                      label="榜单独立 HTTP 代理（可选）"
                      placeholder="http://127.0.0.1:7890"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="form.charts.media_type"
                      :items="CHART_MEDIA_TYPE_OPTIONS"
                      label="默认榜单媒体类型"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model.number="form.charts.min_rating"
                      label="默认最低评分 (0-10)"
                      type="number"
                      step="0.5"
                      min="0"
                      max="10"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model.number="form.charts.year_min"
                      label="默认起始年份"
                      type="number"
                      placeholder="不限"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model.number="form.charts.year_max"
                      label="默认截止年份"
                      type="number"
                      placeholder="不限"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="3">
                    <v-text-field
                      v-model.number="form.charts.limit"
                      label="默认拉取数量 (1-50)"
                      type="number"
                      min="1"
                      max="50"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">命中自动加入追更</div>
                        <div class="ph-switch-row__desc">榜单筛选命中后自动创建追更任务</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.charts.auto_subscribe"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">命中自动转存</div>
                        <div class="ph-switch-row__desc">命中有效网盘资源时自动转存</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.charts.auto_transfer"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">同步后立即触发追更</div>
                        <div class="ph-switch-row__desc">榜单同步完成后马上执行一轮追更</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.charts.run_after_sync"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">榜单命中发送通知</div>
                        <div class="ph-switch-row__desc">发现新上榜作品时推送消息</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.charts.notify"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">追更订阅任务进阶</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model="form.subscriptions.cron"
                      label="追更检查 Cron"
                      placeholder="0 * * * *"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.subscriptions.max_per_run"
                      label="每轮最多处理条数"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="form.subscriptions.keep_days"
                      label="已完成订阅保留天数"
                      type="number"
                      min="1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="form.subscriptions.sources"
                      :items="SEARCH_SOURCE_OPTIONS"
                      label="追更搜索来源"
                      multiple
                      chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-select
                      v-model="form.subscriptions.cloud_types"
                      :items="CLOUD_TYPE_OPTIONS"
                      label="追更目标网盘"
                      multiple
                      chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model.number="form.subscriptions.min_size_mb"
                      label="最小文件体积（MB，0 不限）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model.number="form.subscriptions.max_size_mb"
                      label="最大文件体积（MB，0 不限）"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">命中后自动转存</div>
                        <div class="ph-switch-row__desc">追更搜索到资源后自动转存至网盘</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.subscriptions.auto_transfer"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">追更命中发送通知</div>
                        <div class="ph-switch-row__desc">追更订阅命中资源时推送提醒</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.subscriptions.notify"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <div class="ph-adv-group-label">自定义通知 Webhook（可选）</div>
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.notify.webhook_url"
                      label="自定义 Webhook URL"
                      placeholder="留空则仅使用宿主通道"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model="form.notify.webhook_token"
                      label="Webhook Bearer Token（敏感）"
                      :placeholder="secretPlaceholder('webhook_token', form.notify.webhook_token)"
                      :type="secretVisible.webhook_token ? 'text' : 'password'"
                      :append-inner-icon="secretVisible.webhook_token ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="secretVisible.webhook_token = !secretVisible.webhook_token"
                    />
                  </v-col>
                </v-row>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </v-window-item>
      </v-window>
    </div>

    <!-- 统一固定高度底栏（与 Page.vue 高度完全对齐） -->
    <div class="panhub-modal-footer">
      <div class="d-flex align-center ga-2 ph-min-w-0">
        <v-chip
          size="small"
          density="compact"
          :color="hasUnsavedChanges ? 'warning' : 'success'"
          variant="tonal"
          :prepend-icon="hasUnsavedChanges ? 'mdi-circle-edit-outline' : 'mdi-check-circle-outline'"
        >
          {{ hasUnsavedChanges ? "有未保存更改" : "当前配置已是最新" }}
        </v-chip>
      </div>
      <div class="d-flex align-center ga-2 flex-shrink-0">
        <v-btn
          variant="text"
          size="small"
          prepend-icon="mdi-restore"
          :disabled="!hasUnsavedChanges || saving"
          @click="handleReset"
        >
          重置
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
      </div>
    </div>

    <!-- 账号编辑弹窗 -->
    <v-dialog v-model="accountDialog.open" max-width="540">
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-2 font-weight-bold py-3 px-4">
          {{ accountDialog.index === null ? "新增网盘账号" : "编辑网盘账号" }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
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
            <v-col cols="12">
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div class="ph-switch-row__title">启用此账号</div>
                  <div class="ph-switch-row__desc">参与 STRM 同步、转存与签到任务</div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch
                    v-model="accountDialog.draft.enabled"
                    color="primary"
                    density="compact"
                    inset
                    hide-details
                  />
                </div>
              </div>
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div class="ph-switch-row__title">开启每日签到</div>
                  <div class="ph-switch-row__desc">按下方 Cron 计划自动执行每日签到</div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch
                    v-model="accountDialog.draft.checkin.enabled"
                    color="primary"
                    density="compact"
                    inset
                    hide-details
                  />
                </div>
              </div>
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
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="accountDialog.open = false">取消</v-btn>
          <v-btn color="primary" variant="flat" size="small" @click="confirmAccountEditor">确定</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- STRM 目录映射编辑弹窗（接入可视化目录选择器） -->
    <v-dialog v-model="mappingDialog.open" max-width="720">
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-2 font-weight-bold py-3 px-4">
          {{ mappingDialog.index === null ? "新增 STRM 目录映射" : "编辑 STRM 目录映射" }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-row dense>
            <v-col cols="12" sm="4">
              <v-select
                v-model="mappingDialog.draft.provider"
                :items="PROVIDER_OPTIONS"
                label="网盘类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="4">
              <v-select
                v-model="mappingDialog.draft.account_id"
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
                v-model="mappingDialog.draft.media_type"
                :items="MEDIA_TYPE_OPTIONS"
                label="媒体类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <!-- 网盘源目录选择器 -->
            <v-col cols="12">
              <div class="ph-field-label">网盘源目录</div>
              <div
                class="ph-dir-picker-field"
                :class="{ 'ph-dir-picker-field--empty': !mappingDialog.draft.remote_path }"
              >
                <v-icon icon="mdi-cloud-outline" size="16" class="ph-dir-picker-field__icon" />
                <span
                  class="ph-dir-picker-field__path"
                  :title="mappingDialog.draft.remote_path || '未选择网盘源目录'"
                >
                  {{ mappingDialog.draft.remote_path || "未选择网盘源目录" }}
                </span>
                <span
                  v-if="mappingDialog.draft.remote_cid || mappingDialog.draft.cloud_cid"
                  class="ph-dir-picker-field__meta"
                >
                  CID: {{ mappingDialog.draft.remote_cid || mappingDialog.draft.cloud_cid }}
                </span>
                <div class="ph-dir-picker-field__actions">
                  <v-btn
                    v-if="mappingDialog.draft.remote_path"
                    icon="mdi-close-circle-outline"
                    variant="text"
                    size="x-small"
                    density="compact"
                    title="清空网盘目录"
                    @click="clearMappingDir('remote')"
                  />
                  <v-btn
                    size="x-small"
                    color="primary"
                    variant="tonal"
                    prepend-icon="mdi-folder-search-outline"
                    @click="openDirPicker('mapping_remote')"
                  >
                    选择目录
                  </v-btn>
                </div>
              </div>
            </v-col>

            <!-- 本地 STRM 目录选择器 -->
            <v-col cols="12">
              <div class="ph-field-label">本地 STRM 输出目录</div>
              <div
                class="ph-dir-picker-field"
                :class="{ 'ph-dir-picker-field--empty': !mappingDialog.draft.local_path }"
              >
                <v-icon icon="mdi-folder-outline" size="16" class="ph-dir-picker-field__icon" />
                <span
                  class="ph-dir-picker-field__path"
                  :title="mappingDialog.draft.local_path || '未选择本地 STRM 目录'"
                >
                  {{ mappingDialog.draft.local_path || "未选择本地 STRM 目录" }}
                </span>
                <div class="ph-dir-picker-field__actions">
                  <v-btn
                    v-if="mappingDialog.draft.local_path"
                    icon="mdi-close-circle-outline"
                    variant="text"
                    size="x-small"
                    density="compact"
                    title="清空本地目录"
                    @click="clearMappingDir('local')"
                  />
                  <v-btn
                    size="x-small"
                    color="primary"
                    variant="tonal"
                    prepend-icon="mdi-folder-search-outline"
                    @click="openDirPicker('mapping_local')"
                  >
                    选择目录
                  </v-btn>
                </div>
              </div>
            </v-col>

            <v-col cols="12" sm="6">
              <v-select
                v-model="mappingDialog.draft.url_mode"
                :items="URL_MODE_OPTIONS"
                label="STRM 链接模式"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-select
                v-model="mappingDialog.draft.conflict"
                :items="CONFLICT_OPTIONS"
                label="文件冲突策略"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12">
              <v-combobox
                v-model="mappingDialog.draft.extensions"
                :items="DEFAULT_MEDIA_EXTENSIONS"
                label="允许的媒体后缀"
                multiple
                chips
                closable-chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12">
              <v-combobox
                v-model="mappingDialog.draft.exclude_patterns"
                label="排除路径/文件模式（可选）"
                multiple
                chips
                closable-chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12">
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div class="ph-switch-row__title">启用此映射</div>
                  <div class="ph-switch-row__desc">关闭后同步任务将跳过该目录</div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch
                    v-model="mappingDialog.draft.enabled"
                    color="primary"
                    density="compact"
                    inset
                    hide-details
                  />
                </div>
              </div>
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div class="ph-switch-row__title">递归扫描子目录</div>
                  <div class="ph-switch-row__desc">遍历源目录下的所有嵌套子文件夹</div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch
                    v-model="mappingDialog.draft.recursive"
                    color="primary"
                    density="compact"
                    inset
                    hide-details
                  />
                </div>
              </div>
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div class="ph-switch-row__title">清理本地孤立 STRM</div>
                  <div class="ph-switch-row__desc">仅清理本地失效 STRM 文件，绝不删除网盘源文件</div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch
                    v-model="mappingDialog.draft.cleanup_orphan"
                    color="warning"
                    density="compact"
                    inset
                    hide-details
                  />
                </div>
              </div>
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="mappingDialog.open = false">取消</v-btn>
          <v-btn color="primary" variant="flat" size="small" @click="confirmMappingEditor">确定</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Cookie 导入校验弹窗 -->
    <v-dialog v-model="cookieDialog.open" max-width="580">
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-2 font-weight-bold py-3 px-4">
          导入并校验 Cookie
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-select
            v-if="form.accounts.length > 1 && !cookieDialog.lockedAccount"
            v-model="cookieDialog.accountId"
            :items="accountSelectOptions"
            label="选择目标账号"
            density="compact"
            variant="outlined"
            hide-details="auto"
            class="mb-3"
          />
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
            Cookie 将直接提交至后端安全校验并持久化，提交后弹窗自动清空。
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="cookieDialog.open = false">取消</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :loading="cookieDialog.submitting"
            :disabled="!cookieDialog.cookie.trim() || !cookieDialog.accountId"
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
      :plugin-id="pluginId"
      :account-id="qrDialog.accountId"
      :account-name="qrDialog.accountName"
      @success="onQrSuccess"
      @error="(msg) => showError(msg)"
    />

    <!-- 可视化目录选择器弹窗（复用单实例） -->
    <DirectoryPickerDialog
      v-model="dirPicker.open"
      :api="api"
      :plugin-id="pluginId"
      :mode="dirPicker.mode"
      :account-id="dirPicker.accountId"
      :account-name="dirPicker.accountName"
      :provider="dirPicker.provider"
      :initial-path="dirPicker.initialPath"
      :initial-cid="dirPicker.initialCid"
      :title="dirPicker.title"
      @select="onDirPickerSelect"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </v-card>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import "../styles/panhub.css";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import {
  CHART_MEDIA_TYPE_OPTIONS,
  CLOUD_TYPE_OPTIONS,
  CONFLICT_OPTIONS,
  DEFAULT_MEDIA_EXTENSIONS,
  DOUBAN_MODE_OPTIONS,
  LIFE_EVENT_OPTIONS,
  MEDIA_REFRESH_MODE_OPTIONS,
  MEDIA_REFRESH_SERVER_OPTIONS,
  MEDIA_TYPE_OPTIONS,
  NOTIFY_MTYPE_OPTIONS,
  PROVIDER_OPTIONS,
  SEARCH_SOURCE_OPTIONS,
  TRANSFER_CONFLICT_OPTIONS,
  URL_MODE_OPTIONS,
  createDefaultAccount,
  createDefaultMapping,
  formatBytes,
  normalizeConfig,
} from "../config/fields.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSnackbar } from "../composables/useSnackbar.js";
import QrLoginDialog from "./dialogs/QrLoginDialog.vue";
import DirectoryPickerDialog from "./dialogs/DirectoryPickerDialog.vue";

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
const secretVisible = reactive({
  mediawarp_emby_api_key: false,
  pansou_token: false,
  pansou_password: false,
  douban_frodo_api_key: false,
  webhook_token: false,
});
const maskedFlags = reactive({
  media_refresh_api_key: false,
  mediawarp_emby_api_key: false,
  gateway_sign_secret: false,
  pansou_token: false,
  pansou_password: false,
  douban_frodo_api_key: false,
  webhook_token: false,
});
const jsonDrafts = reactive({
  pansou_headers: "{}",
  pansou_extra_params: "{}",
});

const testingMappingId = ref("");
const testingRefresh = ref(false);
const applyingMediaWarp = ref(false);
const loadingHostEmby = ref(false);

const tmdbHostStatus = ref(props.initialConfig?.tmdb_host_status || null);
const hostEmby = ref(props.initialConfig?.host_emby || null);

const form = reactive(normalizeConfig(props.initialConfig));
const savedSnapshot = ref("");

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

const mappingDialog = reactive({
  open: false,
  index: null,
  draft: createDefaultMapping(),
});

const cookieDialog = reactive({
  open: false,
  accountId: "",
  accountName: "",
  lockedAccount: false,
  cookie: "",
  userAgent: "",
  submitting: false,
});

const qrDialog = reactive({
  open: false,
  accountId: "",
  accountName: "",
});

const dirPicker = reactive({
  open: false,
  mode: "cloud",
  title: "",
  accountId: "",
  accountName: "",
  provider: "p115",
  initialPath: "/",
  initialCid: "0",
  target: "",
});

const accountSelectOptions = computed(() =>
  form.accounts.map((acc) => ({
    title: `${acc.name || "未命名"} (${providerLabel(acc.provider)})`,
    value: acc.id,
  })),
);

const enabledMappingCount = computed(
  () => form.strm_mappings.filter((m) => m.enabled).length,
);

const anyMappingEnabled = computed(() => enabledMappingCount.value > 0);

const tmdbNoticeDotClass = computed(() => {
  if (tmdbHostStatus.value?.configured === true) return "ph-readonly-notice__dot--success";
  if (tmdbHostStatus.value?.configured === false) return "ph-readonly-notice__dot--warning";
  return "ph-readonly-notice__dot--muted";
});

const tmdbNoticeText = computed(() => {
  if (tmdbHostStatus.value?.configured === true) {
    return "自动复用 MoviePilot 系统 TMDB 配置：已就绪";
  }
  if (tmdbHostStatus.value?.configured === false) {
    return "自动复用 MoviePilot 系统 TMDB 配置：未在 MoviePilot 系统设置中配置";
  }
  return "自动复用 MoviePilot 系统 TMDB 配置：将自动读取宿主系统配置";
});

const tmdbNoticeTooltip = computed(() => {
  return tmdbHostStatus.value?.message || tmdbNoticeText.value;
});

const tmdbNoticeChipColor = computed(() => {
  if (tmdbHostStatus.value?.configured === true) return "success";
  if (tmdbHostStatus.value?.configured === false) return "warning";
  return "default";
});

const tmdbNoticeChipLabel = computed(() => {
  if (tmdbHostStatus.value?.configured === true) return "已就绪";
  if (tmdbHostStatus.value?.configured === false) return "未配置";
  return "宿主托管";
});

const mediaWarpListenPort = computed(() => {
  const raw = Number(form.mediawarp?.listen_port ?? form.mediawarp?.overrides?.server?.port ?? 9099);
  if (!Number.isNaN(raw) && raw >= 1 && raw <= 65535) return Math.round(raw);
  return 9099;
});

const enabledHostEmbyServers = computed(() => {
  const list = hostEmby.value?.servers || hostEmby.value?.host_servers || [];
  if (!Array.isArray(list)) return [];
  return list.filter((s) => s && s.enabled);
});

const hostEmbySelectOptions = computed(() => {
  const firstEnabled = enabledHostEmbyServers.value[0];
  const autoSubtitle = firstEnabled
    ? `${firstEnabled.name || "Emby"} · ${firstEnabled.host || ""}`
    : "";
  return [
    {
      title: "自动（首个已启用宿主 Emby）",
      value: "",
      subtitle: autoSubtitle,
    },
    ...enabledHostEmbyServers.value.map((s) => ({
      title: s.name || s.host || "Emby",
      value: s.name || "",
      subtitle: s.host || "",
    })),
  ];
});

const selectedHostEmbyServer = computed(() => {
  const servers = enabledHostEmbyServers.value;
  if (!servers.length) return null;
  const target = (form.mediawarp?.emby_server_name || "").trim();
  if (target) {
    const matched = servers.find((s) => s.name === target);
    if (matched) return matched;
  }
  return servers[0];
});

const embyNoticeDotClass = computed(() => {
  if (form.mediawarp?.use_custom_emby) {
    return form.mediawarp?.emby_host?.trim()
      ? "ph-readonly-notice__dot--success"
      : "ph-readonly-notice__dot--warning";
  }
  if (selectedHostEmbyServer.value || hostEmby.value?.source === "host") {
    return "ph-readonly-notice__dot--success";
  }
  if (hostEmby.value && !hostEmby.value.host_emby_available) {
    return "ph-readonly-notice__dot--warning";
  }
  return "ph-readonly-notice__dot--muted";
});

const embyNoticeText = computed(() => {
  if (form.mediawarp?.use_custom_emby) {
    const customHost = (form.mediawarp?.emby_host || "").trim();
    const hasCustomKey = Boolean(
      isSecretConfigured("mediawarp_emby_api_key", form.mediawarp?.emby_api_key) ||
        (form.mediawarp?.emby_api_key || "").trim(),
    );
    if (!customHost) {
      return "已开启自定义 Emby 覆盖，请在下方填写 Emby 服务地址";
    }
    return `自定义 Emby 覆盖：${customHost}${hasCustomKey ? " · 已配置自定义密钥" : ""}`;
  }

  const picked = selectedHostEmbyServer.value;
  if (picked) {
    const name = picked.name || "Emby";
    const host = picked.host || "";
    const keyHint = picked.has_api_key ? " · 已自动复用宿主密钥" : " · 宿主未配置密钥";
    return `已复用 MoviePilot 宿主 Emby 服务：${name}${host ? ` (${host})` : ""}${keyHint}`;
  }

  if (hostEmby.value?.source === "host" && hostEmby.value?.active_host) {
    const name = hostEmby.value.active_server_name || "Emby";
    const keyHint = hostEmby.value.has_api_key ? " · 已自动复用宿主密钥" : "";
    return `已复用 MoviePilot 宿主 Emby 服务：${name} (${hostEmby.value.active_host})${keyHint}`;
  }

  if (hostEmby.value && !hostEmby.value.host_emby_available) {
    return (
      hostEmby.value.message ||
      "未检测到 MoviePilot 已启用的 Emby 媒体服务器，请先在 MoviePilot 媒体服务器设置中配置 Emby，或在下方展开自定义覆盖"
    );
  }

  return "默认自动复用 MoviePilot 宿主 Emby 服务";
});

const embyNoticeTooltip = computed(() => {
  if (hostEmby.value?.message && !form.mediawarp?.use_custom_emby) {
    return `${embyNoticeText.value}（${hostEmby.value.message}）`;
  }
  return embyNoticeText.value;
});

const embyNoticeChipColor = computed(() => {
  if (form.mediawarp?.use_custom_emby) {
    return form.mediawarp?.emby_host?.trim() ? "info" : "warning";
  }
  if (selectedHostEmbyServer.value || hostEmby.value?.source === "host") {
    return "success";
  }
  if (hostEmby.value && !hostEmby.value.host_emby_available) {
    return "warning";
  }
  return "default";
});

const embyNoticeChipLabel = computed(() => {
  if (form.mediawarp?.use_custom_emby) return "自定义覆盖";
  if (selectedHostEmbyServer.value || hostEmby.value?.source === "host") return "宿主复用";
  if (hostEmby.value && !hostEmby.value.host_emby_available) return "未配置";
  return "自动复用";
});

const mediaWarpEmbyKeyPlaceholder = computed(() => {
  const configured =
    isSecretConfigured("mediawarp_emby_api_key", form.mediawarp?.emby_api_key) ||
    Boolean(hostEmby.value?.use_custom_emby && hostEmby.value?.has_api_key);
  return configured
    ? "已配置，留空或保持 *** 不变"
    : "请输入自定义 Emby API Key（仅覆盖时使用）";
});

function serializeState() {
  return JSON.stringify({
    form,
    pansou_headers: jsonDrafts.pansou_headers,
    pansou_extra_params: jsonDrafts.pansou_extra_params,
  });
}

const hasUnsavedChanges = computed(() => {
  if (!savedSnapshot.value) return false;
  return serializeState() !== savedSnapshot.value;
});

function captureSnapshot() {
  savedSnapshot.value = serializeState();
}

function providerLabel(id) {
  return PROVIDER_OPTIONS.find((item) => item.value === id)?.title || id || "未知网盘";
}

function mediaTypeLabel(val) {
  return MEDIA_TYPE_OPTIONS.find((item) => item.value === val)?.title || val || "混合";
}

function accountNameById(id) {
  if (!id) return "未绑定";
  return form.accounts.find((a) => a.id === id)?.name || id.slice(0, 8);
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
  if (acc.auth?.cookie === "***") return "已配置（脱敏）";
  if (acc.auth?.cookie) return "已填写（保存后生效）";
  return "未配置";
}

function syncMaskedAndJsonFromConfig(cfg) {
  const mr = cfg?.media_refresh || {};
  const mw = cfg?.mediawarp || {};
  const gw = cfg?.gateway || {};
  const s = cfg?.search || {};
  const c = cfg?.charts || {};
  const n = cfg?.notify || {};
  maskedFlags.media_refresh_api_key = Boolean(mr.api_key_masked || mr.api_key === "***");
  maskedFlags.mediawarp_emby_api_key = Boolean(mw.emby_api_key_masked || mw.emby_api_key === "***");
  maskedFlags.gateway_sign_secret = Boolean(gw.sign_secret_masked || gw.sign_secret === "***");
  maskedFlags.pansou_token = Boolean(s.pansou_token_masked || s.pansou_token === "***");
  maskedFlags.pansou_password = Boolean(s.pansou_password_masked || s.pansou_password === "***");
  maskedFlags.douban_frodo_api_key = Boolean(
    c.douban_frodo_api_key_masked || c.douban_frodo_api_key === "***",
  );
  maskedFlags.webhook_token = Boolean(n.webhook_token_masked || n.webhook_token === "***");

  if (cfg?.tmdb_host_status && typeof cfg.tmdb_host_status === "object") {
    tmdbHostStatus.value = cfg.tmdb_host_status;
  }
  if (cfg?.host_emby && typeof cfg.host_emby === "object") {
    hostEmby.value = cfg.host_emby;
  }

  try {
    jsonDrafts.pansou_headers = JSON.stringify(form.search?.pansou_headers || {}, null, 2);
  } catch {
    jsonDrafts.pansou_headers = "{}";
  }
  try {
    jsonDrafts.pansou_extra_params = JSON.stringify(form.search?.pansou_extra_params || {}, null, 2);
  } catch {
    jsonDrafts.pansou_extra_params = "{}";
  }
}

function isSecretConfigured(key, currentVal) {
  return Boolean(maskedFlags[key] || currentVal === "***");
}

function secretPlaceholder(key, currentVal) {
  return isSecretConfigured(key, currentVal)
    ? "已配置（留空或保持 *** 不覆盖）"
    : "请输入凭据（脱敏保存）";
}

function syncFromInitialConfig(cfg) {
  const merged = normalizeConfig(cfg);
  Object.keys(merged).forEach((key) => {
    form[key] = merged[key];
  });
  syncMaskedAndJsonFromConfig(cfg);
  captureSnapshot();
}

function handleReset() {
  syncFromInitialConfig(props.initialConfig);
  info("已重置为上次保存的配置");
}

async function fetchConfigMeta() {
  const client = createPanHubClient(props.api, props.pluginId);
  let hasHostEmby = false;
  try {
    const data = await client.get("config");
    if (data?.tmdb_host_status && typeof data.tmdb_host_status === "object") {
      tmdbHostStatus.value = data.tmdb_host_status;
    }
    if (data?.host_emby && typeof data.host_emby === "object") {
      hostEmby.value = data.host_emby;
      hasHostEmby = true;
    }
  } catch {
    // 宿主或旧版后端未提供该字段时静默降级
  }
  if (!hasHostEmby) {
    await refreshHostEmby({ silent: true });
  }
}

async function refreshHostEmby({ silent = false } = {}) {
  loadingHostEmby.value = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.get("host/emby");
    if (data && typeof data === "object") {
      hostEmby.value = data;
      if (!silent) {
        success(data.message || "已刷新 MoviePilot 宿主 Emby 状态");
      }
    }
  } catch (err) {
    if (!silent) {
      showError(extractErrorMessage(err, "获取宿主 Emby 状态失败"));
    }
  } finally {
    loadingHostEmby.value = false;
  }
}

function resolveCloudAccount(preferredId) {
  if (preferredId) {
    const localAcc = form.accounts.find((a) => a.id === preferredId);
    const remoteAcc = remoteAccounts.value.find((a) => a.id === preferredId);
    if (localAcc || remoteAcc) {
      return {
        id: preferredId,
        name: localAcc?.name || remoteAcc?.name || remoteAcc?.info?.nickname || "",
        provider: localAcc?.provider || remoteAcc?.provider || "p115",
      };
    }
  }
  const validRemote = remoteAccounts.value.find((a) => a.auth_status === "valid");
  if (validRemote) {
    const localMatch = form.accounts.find((a) => a.id === validRemote.id);
    return {
      id: validRemote.id,
      name: localMatch?.name || validRemote.name || validRemote.info?.nickname || "",
      provider: localMatch?.provider || validRemote.provider || "p115",
    };
  }
  const enabledLocal = form.accounts.find((a) => a.enabled !== false) || form.accounts[0];
  if (enabledLocal) {
    return {
      id: enabledLocal.id,
      name: enabledLocal.name || "",
      provider: enabledLocal.provider || "p115",
    };
  }
  const anyRemote = remoteAccounts.value[0];
  if (anyRemote) {
    return {
      id: anyRemote.id,
      name: anyRemote.name || anyRemote.info?.nickname || "",
      provider: anyRemote.provider || "p115",
    };
  }
  return null;
}

function openDirPicker(target) {
  const isLocal = target === "mapping_local" || target === "mediawarp_config_dir";
  dirPicker.target = target;
  dirPicker.mode = isLocal ? "local" : "cloud";

  if (!isLocal) {
    const preferredAccountId =
      target === "mapping_remote"
        ? mappingDialog.draft.account_id
        : form.transfer.default_account_id;
    const acc = resolveCloudAccount(preferredAccountId);
    if (!acc) {
      showError("请先在「网盘账号」标签页扫码登录或导入 Cookie 后再选择网盘目录");
      return;
    }
    dirPicker.accountId = acc.id;
    dirPicker.accountName = acc.name;
    dirPicker.provider =
      target === "mapping_remote"
        ? mappingDialog.draft.provider || acc.provider || "p115"
        : acc.provider || "p115";
  } else {
    dirPicker.accountId = "";
    dirPicker.accountName = "";
    dirPicker.provider = "";
  }

  if (target === "mapping_remote") {
    dirPicker.title = "选择网盘源目录";
    dirPicker.initialPath = mappingDialog.draft.remote_path || "/";
    dirPicker.initialCid = String(
      mappingDialog.draft.remote_cid || mappingDialog.draft.cloud_cid || "0",
    );
  } else if (target === "mapping_local") {
    dirPicker.title = "选择本地 STRM 输出目录";
    dirPicker.initialPath = mappingDialog.draft.local_path || "/";
    dirPicker.initialCid = "";
  } else if (target === "transfer_default") {
    dirPicker.title = "选择通用默认转存目录";
    dirPicker.initialPath = form.transfer.default_target_path || "/";
    dirPicker.initialCid = String(form.transfer.default_target_cid || "0");
  } else if (target === "transfer_movie") {
    dirPicker.title = "选择电影默认转存目录";
    dirPicker.initialPath = form.transfer.movie_target_path || "/";
    dirPicker.initialCid = String(form.transfer.movie_target_cid || "0");
  } else if (target === "transfer_tv") {
    dirPicker.title = "选择剧集默认转存目录";
    dirPicker.initialPath = form.transfer.tv_target_path || "/";
    dirPicker.initialCid = String(form.transfer.tv_target_cid || "0");
  } else if (target === "mediawarp_config_dir") {
    dirPicker.title = "选择 MediaWarp 本地配置目录";
    dirPicker.initialPath = form.mediawarp.config_dir || "/";
    dirPicker.initialCid = "";
  }

  dirPicker.open = true;
}

function onDirPickerSelect(sel) {
  if (!sel) return;
  const path = String(sel.path || "/");
  const cid = String(sel.cid || sel.id || "0");

  if (dirPicker.target === "mapping_remote") {
    mappingDialog.draft.remote_path = path;
    mappingDialog.draft.remote_cid = cid;
    if ("cloud_dir" in mappingDialog.draft) mappingDialog.draft.cloud_dir = path;
    if ("cloud_cid" in mappingDialog.draft) mappingDialog.draft.cloud_cid = cid;
    if (!mappingDialog.draft.account_id && dirPicker.accountId) {
      mappingDialog.draft.account_id = dirPicker.accountId;
    }
  } else if (dirPicker.target === "mapping_local") {
    mappingDialog.draft.local_path = path;
  } else if (dirPicker.target === "transfer_default") {
    form.transfer.default_target_path = path;
    form.transfer.default_target_cid = cid;
  } else if (dirPicker.target === "transfer_movie") {
    form.transfer.movie_target_path = path;
    form.transfer.movie_target_cid = cid;
  } else if (dirPicker.target === "transfer_tv") {
    form.transfer.tv_target_path = path;
    form.transfer.tv_target_cid = cid;
  } else if (dirPicker.target === "mediawarp_config_dir") {
    form.mediawarp.config_dir = path;
  }
}

function clearTransferDir(kind) {
  if (kind === "default") {
    form.transfer.default_target_path = "/";
    form.transfer.default_target_cid = "";
  } else if (kind === "movie") {
    form.transfer.movie_target_path = "";
    form.transfer.movie_target_cid = "";
  } else if (kind === "tv") {
    form.transfer.tv_target_path = "";
    form.transfer.tv_target_cid = "";
  }
}

function clearMappingDir(kind) {
  if (kind === "remote") {
    mappingDialog.draft.remote_path = "";
    mappingDialog.draft.remote_cid = "";
    if ("cloud_dir" in mappingDialog.draft) mappingDialog.draft.cloud_dir = "";
    if ("cloud_cid" in mappingDialog.draft) mappingDialog.draft.cloud_cid = "";
  } else if (kind === "local") {
    mappingDialog.draft.local_path = "";
  }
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
  cookieDialog.lockedAccount = true;
  cookieDialog.cookie = "";
  cookieDialog.userAgent = acc.auth?.user_agent || "";
  cookieDialog.open = true;
}

function openQuickCookieImport() {
  if (!form.accounts.length) {
    const acc = createDefaultAccount();
    form.accounts.push(acc);
  }
  const target = form.accounts[0];
  cookieDialog.accountId = target.id;
  cookieDialog.accountName = target.name;
  cookieDialog.lockedAccount = false;
  cookieDialog.cookie = "";
  cookieDialog.userAgent = target.auth?.user_agent || "";
  cookieDialog.open = true;
}

async function submitCookie() {
  if (!cookieDialog.cookie.trim() || !cookieDialog.accountId) return;
  cookieDialog.submitting = true;
  try {
    const targetAccount = form.accounts.find((a) => a.id === cookieDialog.accountId);
    const res = await importCookie(cookieDialog.accountId, {
      cookie: cookieDialog.cookie.trim(),
      user_agent: cookieDialog.userAgent.trim(),
      validate: true,
      name: targetAccount?.name || cookieDialog.accountName || "115网盘",
      provider: targetAccount?.provider || "115",
    });
    cookieDialog.cookie = "";
    cookieDialog.open = false;
    await fetchAccounts().catch(() => {});
    captureSnapshot();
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
  if (!remoteAccountInfo(accountId)) {
    info("该账号尚未持久化，请先导入 Cookie、扫码登录或保存配置后再测试刷新");
    return;
  }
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

function toggleAllMappings(val) {
  const next = Boolean(val);
  form.strm_mappings.forEach((m) => {
    m.enabled = next;
  });
}

function openMappingEditor(index) {
  mappingDialog.index = index;
  if (index === null) {
    const defaultAccountId = form.accounts[0]?.id || "";
    mappingDialog.draft = createDefaultMapping(defaultAccountId);
  } else {
    const src = form.strm_mappings[index];
    mappingDialog.draft = {
      ...createDefaultMapping(src.account_id || ""),
      ...src,
      remote_path: src.remote_path || src.cloud_dir || "",
      remote_cid: src.remote_cid || src.cloud_cid || "",
      extensions: Array.isArray(src.extensions) ? [...src.extensions] : [...DEFAULT_MEDIA_EXTENSIONS],
      exclude_patterns: Array.isArray(src.exclude_patterns) ? [...src.exclude_patterns] : [],
    };
  }
  mappingDialog.open = true;
}

function confirmMappingEditor() {
  if (!mappingDialog.draft.remote_path?.trim() || !mappingDialog.draft.local_path?.trim()) {
    showError("请先选择网盘源目录和本地 STRM 输出目录");
    return;
  }
  const cloned = {
    ...mappingDialog.draft,
    remote_path: mappingDialog.draft.remote_path.trim(),
    local_path: mappingDialog.draft.local_path.trim(),
    extensions: Array.isArray(mappingDialog.draft.extensions) ? [...mappingDialog.draft.extensions] : [],
    exclude_patterns: Array.isArray(mappingDialog.draft.exclude_patterns)
      ? [...mappingDialog.draft.exclude_patterns]
      : [],
  };
  if (mappingDialog.index === null) {
    form.strm_mappings.push(cloned);
  } else {
    form.strm_mappings.splice(mappingDialog.index, 1, cloned);
  }
  mappingDialog.open = false;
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
    const overrides = JSON.parse(JSON.stringify(form.mediawarp.overrides || {}));
    overrides.server = {
      ...(overrides.server || {}),
      port: mediaWarpListenPort.value,
    };
    const data = await client.post("mediawarp/config/apply", {
      overrides,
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

function parseJsonObjectDraft(rawText, fieldLabel) {
  const trimmed = String(rawText || "").trim();
  if (!trimmed) return {};
  const parsed = JSON.parse(trimmed);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${fieldLabel} 必须是 JSON 对象（如 {"key": "value"}）`);
  }
  return parsed;
}

function buildSavePayload() {
  const payload = JSON.parse(JSON.stringify(form));
  if (payload.mediawarp) {
    const portNum = Number(payload.mediawarp.listen_port);
    const validPort =
      !Number.isNaN(portNum) && portNum >= 1 && portNum <= 65535 ? Math.round(portNum) : 9099;
    payload.mediawarp.managed = true;
    payload.mediawarp.listen_port = validPort;
    payload.mediawarp.emby_server_name = String(payload.mediawarp.emby_server_name || "").trim();
    payload.mediawarp.use_custom_emby = Boolean(payload.mediawarp.use_custom_emby);
    payload.mediawarp.emby_host = String(payload.mediawarp.emby_host || "").trim();
    payload.mediawarp.overrides = payload.mediawarp.overrides || {};
    payload.mediawarp.overrides.server = {
      ...(payload.mediawarp.overrides.server || {}),
      port: validPort,
    };
  }
  payload.search.pansou_headers = parseJsonObjectDraft(
    jsonDrafts.pansou_headers,
    "自定义请求头 (pansou_headers)",
  );
  payload.search.pansou_extra_params = parseJsonObjectDraft(
    jsonDrafts.pansou_extra_params,
    "附加请求参数 (pansou_extra_params)",
  );

  if (payload.subscriptions) {
    const minSize = Number(payload.subscriptions.min_size_mb);
    const maxSize = Number(payload.subscriptions.max_size_mb);
    payload.subscriptions.min_size_mb = !Number.isNaN(minSize) && minSize > 0 ? minSize : 0;
    payload.subscriptions.max_size_mb = !Number.isNaN(maxSize) && maxSize > 0 ? maxSize : 0;
  }
  if (payload.charts) {
    const minRating = Number(payload.charts.min_rating);
    payload.charts.min_rating =
      !Number.isNaN(minRating) && minRating >= 0 ? Math.min(10, minRating) : 0;
    const yearMin =
      payload.charts.year_min === "" || payload.charts.year_min === null || payload.charts.year_min === undefined
        ? null
        : Number(payload.charts.year_min);
    const yearMax =
      payload.charts.year_max === "" || payload.charts.year_max === null || payload.charts.year_max === undefined
        ? null
        : Number(payload.charts.year_max);
    payload.charts.year_min = yearMin !== null && !Number.isNaN(yearMin) && yearMin > 0 ? yearMin : null;
    payload.charts.year_max = yearMax !== null && !Number.isNaN(yearMax) && yearMax > 0 ? yearMax : null;
    const limit = Number(payload.charts.limit);
    payload.charts.limit = !Number.isNaN(limit) && limit >= 1 ? Math.min(50, Math.round(limit)) : 20;
    delete payload.charts.min_vote;
    delete payload.charts.min_year;
    delete payload.charts.tmdb_api_key;
    delete payload.charts.tmdb_bearer_token;
    delete payload.charts.tmdb_token;
  }

  return payload;
}

async function handleSave() {
  saving.value = true;
  try {
    const payload = buildSavePayload();
    emit("save", payload);
    captureSnapshot();
    success("配置已保存");
  } catch (err) {
    showError(extractErrorMessage(err, "配置校验失败"));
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
  syncMaskedAndJsonFromConfig(props.initialConfig);
  captureSnapshot();
  emit("layout", { maxWidth: "1080px" });
  fetchAccounts().catch(() => {});
  fetchConfigMeta();
});
</script>

<style scoped>
.ph-modal-title {
  font-size: 18px;
  font-weight: 700;
  line-height: 1.3;
  color: rgb(var(--v-theme-on-surface));
}

.ph-modal-subtitle {
  font-size: 12.5px;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}

.ph-section-hint {
  font-size: 12.5px;
  font-weight: 400;
  color: rgba(var(--v-theme-on-surface), 0.58);
}

.ph-field-label {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.72);
  margin-bottom: 6px;
}

.ph-adv-title {
  font-size: 14px;
  font-weight: 500;
  min-height: 46px;
}

.ph-adv-group-label {
  font-size: 13px;
  font-weight: 600;
  color: rgba(var(--v-theme-on-surface), 0.72);
  margin-bottom: 10px;
}

.ph-acc-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 16px 10px;
}

.ph-acc-card__name {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.35;
}

.ph-acc-card__sub {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.6);
  line-height: 1.35;
}

.ph-acc-card__body {
  padding: 4px 16px 10px;
}

.ph-kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  line-height: 1.55;
}

.ph-kv-row__k {
  color: rgba(var(--v-theme-on-surface), 0.62);
  flex-shrink: 0;
}

.ph-kv-row__v {
  font-weight: 500;
  max-width: 260px;
}

.ph-acc-card__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 14px;
}

.ph-mapping-title {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
}

.ph-mapping-sub {
  font-size: 12.5px;
  line-height: 1.4;
}
</style>

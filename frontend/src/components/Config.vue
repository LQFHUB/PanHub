<template>
  <div class="panhub-config">
    <v-card flat class="ph-card">
      <!-- 顶部简洁页头 -->
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="38">
            <v-icon icon="mdi-hub-outline" size="22" />
          </v-avatar>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center ga-2">
          <span>PanHub 插件配置</span>
          <v-chip
            size="x-small"
            :color="form.enabled ? 'success' : 'warning'"
            variant="tonal"
          >
            {{ form.enabled ? "已启用" : "已停用" }}
          </v-chip>
        </v-card-title>
        <v-card-subtitle class="text-caption">
          网盘账号 · STRM 与刷新 · 302 与 MediaWarp · 搜索转存 · 榜单通知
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
              状态概览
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

      <!-- 5 个直觉清晰的分组 Tab -->
      <v-tabs
        v-model="activeTab"
        color="primary"
        density="comfortable"
        class="px-3"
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

      <v-divider />

      <v-card-text class="pa-4">
        <v-window v-model="activeTab">
          <!-- ==================== Tab 1: 网盘账号 ==================== -->
          <v-window-item value="accounts">
            <!-- 插件总开关 -->
            <div class="ph-card pa-4 mb-4 d-flex flex-wrap align-center justify-space-between ga-3">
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
            </div>

            <!-- 操作栏 -->
            <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
              <div>
                <div class="text-subtitle-2 font-weight-bold">网盘账号列表</div>
                <div class="text-caption text-medium-emphasis">
                  推荐使用 115 扫码登录，凭据在后端脱敏安全保存
                </div>
              </div>
              <div class="d-flex flex-wrap ga-2">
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
              density="comfortable"
              rounded="lg"
              class="mb-2"
            >
              尚未绑定网盘账号。点击上方「115 扫码登录」即可一秒绑定，或通过「导入 Cookie」手动配置。
            </v-alert>

            <v-row v-else dense>
              <v-col
                v-for="(acc, idx) in form.accounts"
                :key="acc.id"
                cols="12"
                md="6"
              >
                <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column">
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
                    <v-card-title class="text-subtitle-2 font-weight-bold d-flex align-center ga-2 flex-wrap">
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

                  <v-card-text class="pt-1 pb-2 text-caption flex-grow-1">
                    <div class="d-flex align-center justify-space-between mb-1">
                      <span class="text-medium-emphasis">凭据状态</span>
                      <span class="font-weight-medium text-truncate ml-2" style="max-width: 220px;">
                        {{ maskedCookieText(acc) }}
                      </span>
                    </div>
                    <div class="d-flex align-center justify-space-between mb-1">
                      <span class="text-medium-emphasis">每日签到</span>
                      <span>
                        {{ acc.checkin?.enabled ? `开启 (${acc.checkin?.cron || "10 8 * * *"})` : "已关闭" }}
                      </span>
                    </div>
                    <div
                      v-if="remoteAccountInfo(acc.id)?.info?.space_total"
                      class="d-flex align-center justify-space-between"
                    >
                      <span class="text-medium-emphasis">空间用量</span>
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
                      :title="remoteAccountInfo(acc.id) ? '刷新账号状态与空间信息' : '请先导入 Cookie、扫码登录或保存配置后再测试刷新'"
                      @click="handleRefreshAccount(acc.id)"
                    >
                      测试刷新
                    </v-btn>
                    <v-spacer />
                    <v-btn
                      size="x-small"
                      icon="mdi-pencil-outline"
                      variant="text"
                      title="编辑账号与签到计划"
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

          <!-- ==================== Tab 2: STRM 与刷新 ==================== -->
          <v-window-item value="strm">
            <!-- 3 个直觉核心开关 -->
            <v-row dense class="mb-4">
              <v-col cols="12" md="4">
                <div class="ph-card pa-3 h-100 d-flex align-center justify-space-between ga-2">
                  <div class="ph-min-w-0">
                    <div class="text-subtitle-2 font-weight-bold">启用 STRM 同步</div>
                    <div class="text-caption text-medium-emphasis">
                      {{
                        form.strm_mappings.length
                          ? `已启用 ${enabledMappingCount}/${form.strm_mappings.length} 条目录映射`
                          : "请先在下方添加目录映射"
                      }}
                    </div>
                  </div>
                  <v-switch
                    :model-value="anyMappingEnabled"
                    color="primary"
                    inset
                    hide-details
                    :disabled="!form.strm_mappings.length"
                    @update:model-value="toggleAllMappings"
                  />
                </div>
              </v-col>

              <v-col cols="12" md="4">
                <div class="ph-card pa-3 h-100 d-flex align-center justify-space-between ga-2">
                  <div class="ph-min-w-0">
                    <div class="text-subtitle-2 font-weight-bold">115 生活事件实时增量</div>
                    <div class="text-caption text-medium-emphasis">
                      网盘文件变更自动触发增量更新
                    </div>
                  </div>
                  <v-switch
                    v-model="form.life_events.enabled"
                    color="primary"
                    inset
                    hide-details
                  />
                </div>
              </v-col>

              <v-col cols="12" md="4">
                <div class="ph-card pa-3 h-100 d-flex align-center justify-space-between ga-2">
                  <div class="ph-min-w-0">
                    <div class="text-subtitle-2 font-weight-bold">同步后刷新媒体库</div>
                    <div class="text-caption text-medium-emphasis">
                      自动通知 Emby / Jellyfin / Plex 扫描
                    </div>
                  </div>
                  <v-switch
                    v-model="form.media_refresh.enabled"
                    color="primary"
                    inset
                    hide-details
                  />
                </div>
              </v-col>
            </v-row>

            <!-- 目录映射列表（简洁卡片行 + 弹窗编辑） -->
            <div class="ph-card pa-4 mb-4">
              <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
                <div>
                  <div class="text-subtitle-2 font-weight-bold">STRM 目录映射列表</div>
                  <div class="text-caption text-medium-emphasis">
                    将网盘目录映射为本地 STRM 文件，点击编辑可调整详细过滤与冲突策略
                  </div>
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
              >
                尚未配置目录映射，点击右上角「新增映射」添加。
              </v-alert>

              <v-list v-else density="comfortable" class="pa-0 bg-transparent">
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
                      hide-details
                      class="mr-3"
                    />
                  </template>

                  <v-list-item-title class="text-body-2 font-weight-bold d-flex align-center ga-2 flex-wrap">
                    <span class="text-truncate">{{ mapping.remote_path || "/" }}</span>
                    <v-icon icon="mdi-arrow-right" size="15" class="text-medium-emphasis" />
                    <span class="text-truncate text-primary">{{ mapping.local_path || "未设置本地路径" }}</span>
                  </v-list-item-title>

                  <v-list-item-subtitle class="text-caption mt-1 d-flex flex-wrap align-center ga-2">
                    <span>账号：{{ accountNameById(mapping.account_id) }}</span>
                    <v-chip size="x-small" variant="tonal" color="info">
                      {{ mediaTypeLabel(mapping.media_type) }}
                    </v-chip>
                    <v-chip size="x-small" variant="outlined">
                      {{ mapping.url_mode === "direct_302" ? "直链 302" : "网关签名 302" }}
                    </v-chip>
                    <v-chip v-if="mapping.cleanup_orphan" size="x-small" variant="tonal" color="warning">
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
                        icon="mdi-pencil-outline"
                        variant="text"
                        title="编辑映射"
                        @click="openMappingEditor(idx)"
                      />
                      <v-btn
                        size="x-small"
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
            <v-expansion-panels variant="accordion" class="ph-advanced-panels">
              <v-expansion-panel>
                <v-expansion-panel-title class="text-subtitle-2 font-weight-medium">
                  <v-icon icon="mdi-tune-variant" size="18" class="mr-2 text-medium-emphasis" />
                  高级设置（同步调度、并发重试、生活事件与媒体库刷新参数）
                </v-expansion-panel-title>
                <v-expansion-panel-text class="pt-3">
                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    同步调度与性能参数
                  </div>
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
                    <v-col cols="12" sm="4" class="d-flex align-center">
                      <v-checkbox
                        v-model="form.sync.include_hidden"
                        label="扫描隐藏文件/目录"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                    </v-col>
                    <v-col cols="12" sm="6">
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
                    <v-col cols="12" sm="6">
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
                  </v-row>

                  <v-divider class="my-3" />

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    生活事件进阶参数
                  </div>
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
                    <span class="text-caption font-weight-bold text-medium-emphasis">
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
            <div class="ph-card pa-4 mb-4">
              <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
                <div>
                  <div class="text-subtitle-2 font-weight-bold">302 直链签名网关</div>
                  <div class="text-caption text-medium-emphasis">
                    为 STRM 文件提供高性能 302 重定向直链，不消耗服务器带宽
                  </div>
                </div>
                <v-switch
                  v-model="form.gateway.enabled"
                  color="primary"
                  inset
                  hide-details
                  :label="form.gateway.enabled ? '已启用' : '已关闭'"
                />
              </div>

              <v-text-field
                v-model="form.gateway.public_base_url"
                label="公网 / 外部访问地址 (public_base_url)"
                placeholder="例如：https://media.example.com"
                hint="写入 STRM 文件中的 302 跳转基址，确保播放器可访问"
                persistent-hint
                density="compact"
                variant="outlined"
              />
            </div>

            <!-- 核心区：MediaWarp 托管 -->
            <div class="ph-card pa-4 mb-4">
              <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
                <div>
                  <div class="text-subtitle-2 font-weight-bold">MediaWarp 托管与增强</div>
                  <div class="text-caption text-medium-emphasis">
                    与 Emby 反代协同实现 302 直链播放、外置播放器与共同观影
                  </div>
                </div>
                <div class="d-flex align-center ga-2">
                  <v-btn
                    size="small"
                    variant="tonal"
                    color="primary"
                    prepend-icon="mdi-content-save-cog-outline"
                    :loading="applyingMediaWarp"
                    :disabled="!form.mediawarp.enabled"
                    @click="applyMediaWarpConfig"
                  >
                    应用配置
                  </v-btn>
                  <v-switch
                    v-model="form.mediawarp.enabled"
                    color="primary"
                    inset
                    hide-details
                    :label="form.mediawarp.enabled ? '已启用' : '已关闭'"
                  />
                </div>
              </div>

              <v-row dense>
                <v-col cols="12" sm="6">
                  <v-text-field
                    v-model="form.mediawarp.base_url"
                    label="MediaWarp 服务地址"
                    placeholder="例如：http://127.0.0.1:9099"
                    density="compact"
                    variant="outlined"
                    hide-details="auto"
                    :disabled="!form.mediawarp.enabled"
                  />
                </v-col>
                <v-col cols="12" sm="6" class="d-flex flex-wrap align-center ga-4">
                  <v-switch
                    v-model="form.mediawarp.managed"
                    label="由插件托管进程"
                    color="primary"
                    density="compact"
                    hide-details
                    :disabled="!form.mediawarp.enabled"
                  />
                  <v-switch
                    v-model="form.mediawarp.overrides.custom.external_player"
                    label="外置播放器"
                    color="primary"
                    density="compact"
                    hide-details
                    :disabled="!form.mediawarp.enabled"
                  />
                  <v-switch
                    v-model="form.mediawarp.overrides.custom.video_together"
                    label="共同观影"
                    color="primary"
                    density="compact"
                    hide-details
                    :disabled="!form.mediawarp.enabled"
                  />
                </v-col>
              </v-row>
            </div>

            <!-- 可折叠高级设置 -->
            <v-expansion-panels variant="accordion" class="ph-advanced-panels">
              <v-expansion-panel>
                <v-expansion-panel-title class="text-subtitle-2 font-weight-medium">
                  <v-icon icon="mdi-tune-variant" size="18" class="mr-2 text-medium-emphasis" />
                  高级设置（签名密钥、缓存 TTL、CIDR/UA 及 MediaWarp 进程与覆写参数）
                </v-expansion-panel-title>
                <v-expansion-panel-text class="pt-3">
                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    302 网关安全与缓存参数
                  </div>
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
                    <v-col cols="12" sm="6" class="d-flex align-center">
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

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    MediaWarp 目录、二进制与高级覆写
                  </div>
                  <v-row dense>
                    <v-col cols="12" sm="4">
                      <v-text-field
                        v-model="form.mediawarp.config_dir"
                        label="配置目录 (config_dir)"
                        placeholder="/config/mediawarp"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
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
                        v-model.number="form.mediawarp.overrides.server.port"
                        label="监听端口 (server.port)"
                        type="number"
                        min="1"
                        max="65535"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="12" sm="8">
                      <v-text-field
                        v-model="form.mediawarp.overrides.proxy.emby_host"
                        label="上游 Emby 地址 (proxy.emby_host)"
                        placeholder="例如：http://emby:8096"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="12" class="d-flex flex-wrap ga-4">
                      <v-switch
                        v-model="form.mediawarp.overrides.proxy.enable"
                        label="启用反代转发 (proxy.enable)"
                        color="primary"
                        density="compact"
                        hide-details
                      />
                      <v-switch
                        v-model="form.mediawarp.overrides.strm.enable"
                        label="启用 STRM 直链拦截 (strm.enable)"
                        color="primary"
                        density="compact"
                        hide-details
                      />
                    </v-col>
                  </v-row>
                </v-expansion-panel-text>
              </v-expansion-panel>
            </v-expansion-panels>
          </v-window-item>

          <!-- ==================== Tab 4: 搜索与转存 ==================== -->
          <v-window-item value="search">
            <!-- 核心区：搜索源 -->
            <div class="ph-card pa-4 mb-4">
              <div class="text-subtitle-2 font-weight-bold mb-3">网盘搜索源</div>
              <v-row dense>
                <v-col cols="12" sm="4" class="d-flex align-center">
                  <v-switch
                    v-model="form.search.pansou_enabled"
                    label="启用 PanSou 聚合搜索"
                    color="primary"
                    inset
                    hide-details
                  />
                </v-col>
                <v-col cols="12" sm="8">
                  <v-text-field
                    v-model="form.search.pansou_url"
                    label="PanSou 服务地址"
                    placeholder="例如：http://127.0.0.1:8888"
                    density="compact"
                    variant="outlined"
                    hide-details="auto"
                    :disabled="!form.search.pansou_enabled"
                  />
                </v-col>

                <v-col cols="12" class="my-1">
                  <v-divider />
                </v-col>

                <v-col cols="12" sm="4" class="d-flex align-center">
                  <v-switch
                    v-model="form.search.tg_enabled"
                    label="启用 Telegram 公开频道"
                    color="primary"
                    inset
                    hide-details
                  />
                </v-col>
                <v-col cols="12" sm="8">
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
                </v-col>
              </v-row>
            </div>

            <!-- 核心区：默认转存目标 -->
            <div class="ph-card pa-4 mb-4">
              <div class="text-subtitle-2 font-weight-bold mb-3">默认转存目标</div>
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
                  <v-text-field
                    v-model="form.transfer.default_target_path"
                    label="通用默认转存目录"
                    placeholder="/"
                    density="compact"
                    variant="outlined"
                    hide-details="auto"
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <v-text-field
                    v-model="form.transfer.movie_target_path"
                    label="电影默认转存目录 (movie_target_path)"
                    placeholder="例如：/影视/电影"
                    density="compact"
                    variant="outlined"
                    hide-details="auto"
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <v-text-field
                    v-model="form.transfer.tv_target_path"
                    label="剧集默认转存目录 (tv_target_path)"
                    placeholder="例如：/影视/剧集"
                    density="compact"
                    variant="outlined"
                    hide-details="auto"
                  />
                </v-col>
              </v-row>
            </div>

            <!-- 可折叠高级设置 -->
            <v-expansion-panels variant="accordion" class="ph-advanced-panels">
              <v-expansion-panel>
                <v-expansion-panel-title class="text-subtitle-2 font-weight-medium">
                  <v-icon icon="mdi-tune-variant" size="18" class="mr-2 text-medium-emphasis" />
                  高级设置（PanSou 认证/过滤、TG 抓取频率、搜索缓存与转存策略）
                </v-expansion-panel-title>
                <v-expansion-panel-text class="pt-3">
                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    PanSou 认证与过滤参数
                  </div>
                  <v-row dense class="mb-3">
                    <v-col cols="12" sm="4" class="d-flex align-center">
                      <v-switch
                        v-model="form.search.pansou_auth_enabled"
                        label="启用 PanSou 鉴权"
                        color="primary"
                        density="compact"
                        hide-details
                      />
                    </v-col>
                    <v-col cols="12" sm="4">
                      <v-text-field
                        v-model="form.search.pansou_username"
                        label="PanSou 用户名"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                        :disabled="!form.search.pansou_auth_enabled"
                      />
                    </v-col>
                    <v-col cols="12" sm="4">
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
                    <v-col cols="12" sm="4" class="d-flex align-center">
                      <v-checkbox
                        v-model="form.search.pansou_refresh"
                        label="默认请求实时刷新"
                        density="compact"
                        hide-details
                        color="primary"
                      />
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

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    Telegram 抓取、搜索缓存与代理
                  </div>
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

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    转存执行策略
                  </div>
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
                    <v-col cols="12" class="d-flex flex-wrap ga-4 pt-1">
                      <v-checkbox
                        v-model="form.transfer.enabled"
                        label="启用转存功能"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.transfer.create_subdir"
                        label="按资源标题自动建子目录"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.transfer.skip_existing"
                        label="跳过已存在文件"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.transfer.auto_strm_sync"
                        label="转存后自动触发 STRM 增量同步"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.transfer.notify"
                        label="转存完成后发送通知"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                    </v-col>
                  </v-row>
                </v-expansion-panel-text>
              </v-expansion-panel>
            </v-expansion-panels>
          </v-window-item>

          <!-- ==================== Tab 5: 榜单与通知 ==================== -->
          <v-window-item value="charts_notify">
            <!-- 核心区：TMDB & 定时同步 -->
            <div class="ph-card pa-4 mb-4">
              <div class="text-subtitle-2 font-weight-bold mb-3">影视榜单与追更核心设置</div>
              <v-row dense>
                <v-col cols="12">
                  <v-text-field
                    v-model="form.charts.tmdb_api_key"
                    label="TMDB API Key"
                    :placeholder="secretPlaceholder('tmdb_api_key', form.charts.tmdb_api_key)"
                    hint="留空时自动尝试复用 MoviePilot 宿主 TMDB_API_KEY"
                    persistent-hint
                    :type="secretVisible.tmdb_api_key ? 'text' : 'password'"
                    :append-inner-icon="secretVisible.tmdb_api_key ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                    density="compact"
                    variant="outlined"
                    class="mb-2"
                    @click:append-inner="secretVisible.tmdb_api_key = !secretVisible.tmdb_api_key"
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <div class="d-flex align-center justify-space-between rounded-lg border pa-3">
                    <div>
                      <div class="text-body-2 font-weight-medium">榜单定时同步</div>
                      <div class="text-caption text-medium-emphasis">
                        按计划自动同步已启用的自动榜单订阅
                      </div>
                    </div>
                    <v-switch
                      v-model="form.charts.enabled"
                      color="primary"
                      inset
                      hide-details
                    />
                  </div>
                </v-col>
                <v-col cols="12" sm="6">
                  <div class="d-flex align-center justify-space-between rounded-lg border pa-3">
                    <div>
                      <div class="text-body-2 font-weight-medium">追更定时检查</div>
                      <div class="text-caption text-medium-emphasis">
                        定时搜索追更订阅并自动转存新资源
                      </div>
                    </div>
                    <v-switch
                      v-model="form.subscriptions.enabled"
                      color="primary"
                      inset
                      hide-details
                    />
                  </div>
                </v-col>
              </v-row>
            </div>

            <!-- 核心区：通知设置 -->
            <div class="ph-card pa-4 mb-4">
              <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
                <div>
                  <div class="text-subtitle-2 font-weight-bold">消息通知</div>
                  <div class="text-caption text-medium-emphasis">
                    通过 MoviePilot 宿主消息通道推送签到、转存与订阅命中提醒
                  </div>
                </div>
                <v-switch
                  v-model="form.notify.enabled"
                  color="primary"
                  inset
                  hide-details
                  :label="form.notify.enabled ? '已启用' : '已关闭'"
                />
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
            <v-expansion-panels variant="accordion" class="ph-advanced-panels">
              <v-expansion-panel>
                <v-expansion-panel-title class="text-subtitle-2 font-weight-medium">
                  <v-icon icon="mdi-tune-variant" size="18" class="mr-2 text-medium-emphasis" />
                  高级设置（TMDB/豆瓣进阶参数、榜单过滤默认值、追更与 Webhook）
                </v-expansion-panel-title>
                <v-expansion-panel-text class="pt-3">
                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    TMDB / 豆瓣与榜单同步进阶
                  </div>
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
                    <v-col cols="12" sm="8">
                      <v-text-field
                        v-model="form.charts.tmdb_bearer_token"
                        label="TMDB Read Access Token (Bearer，敏感)"
                        :placeholder="secretPlaceholder('tmdb_bearer_token', form.charts.tmdb_bearer_token)"
                        :type="secretVisible.tmdb_bearer_token ? 'text' : 'password'"
                        :append-inner-icon="secretVisible.tmdb_bearer_token ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                        @click:append-inner="secretVisible.tmdb_bearer_token = !secretVisible.tmdb_bearer_token"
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
                    <v-col cols="12" sm="3">
                      <v-text-field
                        v-model="form.charts.tmdb_language"
                        label="TMDB 语言"
                        placeholder="zh-CN"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="12" sm="3">
                      <v-text-field
                        v-model="form.charts.tmdb_region"
                        label="TMDB 地区"
                        placeholder="CN"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="12" sm="4">
                      <v-select
                        v-model="form.charts.douban_mode"
                        :items="DOUBAN_MODE_OPTIONS"
                        label="豆瓣接口模式"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="12" sm="4">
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
                    <v-col cols="12" sm="4">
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
                    <v-col cols="12" class="d-flex flex-wrap ga-4 pt-1">
                      <v-checkbox
                        v-model="form.charts.auto_subscribe"
                        label="命中自动加入追更"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.charts.auto_transfer"
                        label="命中自动转存"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.charts.run_after_sync"
                        label="同步后立即触发追更"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.charts.notify"
                        label="榜单命中发送通知"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                    </v-col>
                  </v-row>

                  <v-divider class="my-3" />

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    追更订阅任务进阶
                  </div>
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
                    <v-col cols="12" class="d-flex flex-wrap ga-4 pt-1">
                      <v-checkbox
                        v-model="form.subscriptions.auto_transfer"
                        label="命中后自动转存"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                      <v-checkbox
                        v-model="form.subscriptions.notify"
                        label="追更命中发送通知"
                        density="compact"
                        hide-details
                        color="primary"
                      />
                    </v-col>
                  </v-row>

                  <v-divider class="my-3" />

                  <div class="text-caption font-weight-bold text-medium-emphasis mb-2">
                    自定义通知 Webhook（可选）
                  </div>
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
      </v-card-text>

      <!-- 底部固定/醒目保存栏 -->
      <div class="ph-sticky-bar">
        <div class="d-flex align-center ga-2">
          <v-chip
            size="small"
            :color="hasUnsavedChanges ? 'warning' : 'success'"
            variant="tonal"
            :prepend-icon="hasUnsavedChanges ? 'mdi-circle-edit-outline' : 'mdi-check-circle-outline'"
          >
            {{ hasUnsavedChanges ? "有未保存更改" : "当前配置已是最新" }}
          </v-chip>
        </div>
        <div class="d-flex align-center ga-2">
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
    </v-card>

    <!-- 账号编辑弹窗 -->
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

    <!-- STRM 目录映射编辑弹窗 -->
    <v-dialog v-model="mappingDialog.open" max-width="620">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          {{ mappingDialog.index === null ? "新增 STRM 目录映射" : "编辑 STRM 目录映射" }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pt-4">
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
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="mappingDialog.draft.remote_path"
                label="网盘源目录"
                placeholder="/影视/电影"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="mappingDialog.draft.local_path"
                label="本地 STRM 目录"
                placeholder="/media/strm/115/movies"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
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
            <v-col cols="12" class="d-flex flex-wrap ga-4 pt-1">
              <v-checkbox
                v-model="mappingDialog.draft.enabled"
                label="启用此映射"
                density="compact"
                hide-details
                color="primary"
              />
              <v-checkbox
                v-model="mappingDialog.draft.recursive"
                label="递归扫描子目录"
                density="compact"
                hide-details
                color="primary"
              />
              <v-checkbox
                v-model="mappingDialog.draft.cleanup_orphan"
                label="清理本地孤立 STRM（绝不删网盘文件）"
                density="compact"
                hide-details
                color="warning"
              />
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="mappingDialog.open = false">取消</v-btn>
          <v-btn color="primary" variant="flat" size="small" @click="confirmMappingEditor">确定</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Cookie 导入校验弹窗 -->
    <v-dialog v-model="cookieDialog.open" max-width="520">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          导入并校验 Cookie
        </v-card-title>
        <v-divider />
        <v-card-text class="pt-4">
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
        <v-card-actions class="px-4 py-3">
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

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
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
  pansou_token: false,
  pansou_password: false,
  tmdb_api_key: false,
  tmdb_bearer_token: false,
  douban_frodo_api_key: false,
  webhook_token: false,
});
const maskedFlags = reactive({
  media_refresh_api_key: false,
  gateway_sign_secret: false,
  pansou_token: false,
  pansou_password: false,
  tmdb_api_key: false,
  tmdb_bearer_token: false,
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
  const gw = cfg?.gateway || {};
  const s = cfg?.search || {};
  const c = cfg?.charts || {};
  const n = cfg?.notify || {};
  maskedFlags.media_refresh_api_key = Boolean(mr.api_key_masked || mr.api_key === "***");
  maskedFlags.gateway_sign_secret = Boolean(gw.sign_secret_masked || gw.sign_secret === "***");
  maskedFlags.pansou_token = Boolean(s.pansou_token_masked || s.pansou_token === "***");
  maskedFlags.pansou_password = Boolean(s.pansou_password_masked || s.pansou_password === "***");
  maskedFlags.tmdb_api_key = Boolean(c.tmdb_api_key_masked || c.tmdb_api_key === "***");
  maskedFlags.tmdb_bearer_token = Boolean(c.tmdb_bearer_token_masked || c.tmdb_bearer_token === "***");
  maskedFlags.douban_frodo_api_key = Boolean(
    c.douban_frodo_api_key_masked || c.douban_frodo_api_key === "***",
  );
  maskedFlags.webhook_token = Boolean(n.webhook_token_masked || n.webhook_token === "***");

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
      extensions: Array.isArray(src.extensions) ? [...src.extensions] : [...DEFAULT_MEDIA_EXTENSIONS],
      exclude_patterns: Array.isArray(src.exclude_patterns) ? [...src.exclude_patterns] : [],
    };
  }
  mappingDialog.open = true;
}

function confirmMappingEditor() {
  if (!mappingDialog.draft.remote_path?.trim() || !mappingDialog.draft.local_path?.trim()) {
    showError("请填写网盘源目录和本地 STRM 目录");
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
  }

  // 脱敏字段原样回传 "***"（若后端下发了 "***" 且未修改，保持原样避免覆盖后端密文）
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
  emit("layout", { maxWidth: 1120 });
  fetchAccounts().catch(() => {});
});
</script>

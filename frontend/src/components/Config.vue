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
            网盘账号 · STRM 与刷新 · 302 与 MediaWarp · 搜索转存 · 榜单通知 · 级联删除
          </div>
        </div>
      </div>

      <div class="d-flex align-center ga-2 flex-shrink-0">
        <v-btn
          v-if="showSwitch"
          variant="tonal"
          size="small"
          prepend-icon="mdi-view-dashboard-outline"
          @click="requestLeave('switch')"
        >
          状态概览
        </v-btn>
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          density="compact"
          title="关闭"
          @click="requestLeave('close')"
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
        <v-tab value="cascade_delete" prepend-icon="mdi-delete-sweep-outline">
          级联删除
        </v-tab>
      </v-tabs>
    </div>

    <!-- 唯一内容滚动区 -->
    <div ref="modalBodyRef" class="panhub-modal-body">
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
                  variant="text"
                  prepend-icon="mdi-plus"
                  @click="openAccountEditor(null)"
                >
                  手动新增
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
                    <v-alert
                      v-if="!remoteAccountInfo(acc.id)"
                      type="warning"
                      variant="tonal"
                      density="compact"
                      class="mt-2 mb-1 text-caption"
                    >
                      待绑定凭据：请点击下方「扫码重登」或「导入 Cookie」完成授权
                    </v-alert>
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
                <div class="ph-switch-row__desc">
                  通知 Emby / Jellyfin / Plex 扫描新增或变更的 STRM 路径
                  <template v-if="form.media_refresh.enabled">
                    · 当前：<strong>{{ mediaRefreshSummary }}</strong>
                    <v-btn
                      variant="text"
                      size="x-small"
                      color="primary"
                      class="px-1 ml-1"
                      @click="expandStrmAdvanced"
                    >
                      展开详细配置
                    </v-btn>
                  </template>
                </div>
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
          <v-expansion-panels v-model="advPanels.strm" variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel value="adv">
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
                      label="失败重试次数 (1-10)"
                      type="number"
                      min="1"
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

            <div class="d-flex flex-column ga-2">
              <div class="d-flex flex-column flex-sm-row align-stretch align-sm-start ga-2">
                <v-text-field
                  v-model="form.gateway.public_base_url"
                  label="MoviePilot 访问地址（用于生成 STRM 302 链接）"
                  placeholder="例如：http://192.0.2.10:3000（局域网）或 https://mp.example.com（外网）"
                  :rules="[validatePublicBaseUrlRule]"
                  density="compact"
                  variant="outlined"
                  clearable
                  hide-details="auto"
                  class="flex-grow-1"
                />
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-web-check"
                  class="flex-shrink-0 mt-sm-1"
                  @click="fillCurrentOrigin"
                >
                  使用当前访问地址
                </v-btn>
              </div>

              <!-- 分段填写说明 -->
              <div class="ph-url-guide text-caption text-medium-emphasis">
                <div><strong>局域网观看：</strong>填写播放器可访问的 MoviePilot 内网地址（含协议与端口，如 <code>http://192.0.2.10:3000</code>）。</div>
                <div><strong>外网播放：</strong>填写已反代或端口映射的 MoviePilot 公网域名（如 <code>https://mp.example.com</code>）。</div>
                <div><strong>留空说明：</strong>仅需填写站点根地址，不要包含 <code>/api/v1/...</code>；留空时可能生成相对路径导致播放器无法播放。</div>
              </div>

              <!-- 留空风险告警 -->
              <v-alert
                v-if="showPublicBaseUrlEmptyWarning"
                type="warning"
                variant="tonal"
                density="compact"
                class="text-caption"
              >
                当前已启用 302 直链网关但未填写 MoviePilot 访问地址，生成的 .strm 文件将可能包含相对路径，导致 Emby / Jellyfin / Infuse / PotPlayer 无法播放。建议立即点击「使用当前访问地址」或手动填写。
              </v-alert>

              <!-- 实时 .strm 链接预览 -->
              <div v-if="normalizedPublicBaseUrl" class="ph-strm-preview">
                <span class="ph-strm-preview__label">STRM 链接预览</span>
                <code class="ph-strm-preview__url">
                  {{ normalizedPublicBaseUrl }}/api/v1/plugin/{{ pluginId || "PanHub" }}/direct-link/&lt;签名Token&gt;
                </code>
              </div>
            </div>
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
                      label="自定义 Emby 地址"
                      placeholder="例如：http://emby:8096"
                      hint="仅开启自定义覆盖时生效（emby_host）"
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
          <v-expansion-panels v-model="advPanels.gateway" variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel value="adv">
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
                      label="MediaWarp 可执行文件路径"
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
                      label="本机监听端口"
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
                        <div class="ph-switch-row__title">启用反代转发</div>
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
                        <div class="ph-switch-row__title">启用 STRM 直链拦截</div>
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
          <v-expansion-panels v-model="advPanels.search" variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel value="adv">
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
                      label="自定义请求头 JSON"
                      placeholder='{"X-Custom-Header": "value"}'
                      :error-messages="jsonErrors.pansou_headers"
                      rows="2"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @blur="validateJsonDraft('pansou_headers', '自定义请求头')"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-textarea
                      v-model="jsonDrafts.pansou_extra_params"
                      label="附加请求参数 JSON"
                      placeholder='{"res": "merge"}'
                      :error-messages="jsonErrors.pansou_extra_params"
                      rows="2"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @blur="validateJsonDraft('pansou_extra_params', '附加请求参数')"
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
                      label="最大并发转存数 (1-4)"
                      type="number"
                      min="1"
                      max="4"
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
                        <div class="ph-switch-row__desc">
                          {{
                            form.transfer.conflict_policy === "skip"
                              ? "检测到目标目录已有同名资源时自动跳过"
                              : "当前冲突策略非 skip，将以「重名冲突策略」为准"
                          }}
                        </div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.transfer.skip_existing"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                          :disabled="form.transfer.conflict_policy !== 'skip'"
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
          <v-expansion-panels v-model="advPanels.charts_notify" variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel value="adv">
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
                      min="1900"
                      max="2100"
                      placeholder="不限"
                      clearable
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
                      min="1900"
                      max="2100"
                      placeholder="不限"
                      clearable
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

        <!-- ==================== Tab 6: 级联删除 ==================== -->
        <v-window-item value="cascade_delete">
          <!-- 顶部安全状态横幅（4 种状态：已熔断 / 已关闭 / 演练模式 / 已启用实删） -->
          <div class="mb-3">
            <!-- 状态 1：已触发熔断暂停 -->
            <v-alert
              v-if="cascadeBannerMode === 'circuit_open'"
              type="error"
              variant="tonal"
              rounded="lg"
              density="compact"
              border="start"
            >
              <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                <div class="ph-min-w-0">
                  <div class="d-flex flex-wrap align-center ga-2 font-weight-bold text-body-2">
                    <span>级联删除已触发批量熔断暂停</span>
                    <v-chip size="x-small" color="error" variant="flat">
                      窗口计数 {{ cascadeStatus.window_count ?? 0 }} / {{ cascadeStatus.max_batch_delete ?? form.cascade_delete.max_batch_delete }}
                    </v-chip>
                    <v-chip size="x-small" color="error" variant="outlined">
                      时间窗 {{ cascadeStatus.window_seconds ?? form.cascade_delete.circuit_window_seconds }} 秒
                    </v-chip>
                  </div>
                  <div class="text-caption mt-1">
                    熔断原因：{{ cascadeStatus.circuit_reason || "短时间内删除数量超过安全阈值，已自动暂停后续删除操作" }}
                    <span v-if="cascadeStatus.circuit_opened_at" class="ml-2 opacity-80">
                      （触发于 {{ formatTimestamp(cascadeStatus.circuit_opened_at) }}）
                    </span>
                  </div>
                  <div class="text-caption opacity-80 mt-1">
                    排查异常删除来源并确认安全后，点击右侧「一键解除熔断」恢复运行。
                  </div>
                </div>
                <div class="d-flex align-center ga-1 flex-shrink-0">
                  <v-btn
                    size="small"
                    color="error"
                    variant="flat"
                    prepend-icon="mdi-shield-refresh-outline"
                    :loading="resettingBreaker"
                    @click="handleResetCascadeBreaker"
                  >
                    一键解除熔断
                  </v-btn>
                  <v-btn
                    size="small"
                    icon="mdi-refresh"
                    variant="text"
                    title="刷新级联删除状态"
                    :loading="loadingCascadeStatus"
                    @click="fetchCascadeStatus"
                  />
                </div>
              </div>
            </v-alert>

            <!-- 状态 2：已关闭 -->
            <v-alert
              v-else-if="cascadeBannerMode === 'disabled'"
              color="secondary"
              variant="tonal"
              rounded="lg"
              density="compact"
              icon="mdi-shield-off-outline"
            >
              <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                <div class="ph-min-w-0">
                  <div class="font-weight-bold text-body-2">级联删除当前已关闭（安全待机）</div>
                  <div class="text-caption mt-1">
                    不会响应 Emby 或本地文件删除事件。建议先使用下方「安全演练（Dry-Run）」验证路径映射与清理范围，确认无误后再开启。
                  </div>
                </div>
                <v-btn
                  size="x-small"
                  variant="text"
                  prepend-icon="mdi-refresh"
                  :loading="loadingCascadeStatus"
                  @click="fetchCascadeStatus"
                >
                  刷新状态
                </v-btn>
              </div>
            </v-alert>

            <!-- 状态 3：演练模式（Dry-Run） -->
            <v-alert
              v-else-if="cascadeBannerMode === 'dry_run'"
              type="info"
              variant="tonal"
              rounded="lg"
              density="compact"
              border="start"
            >
              <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                <div class="ph-min-w-0">
                  <div class="d-flex flex-wrap align-center ga-2 font-weight-bold text-body-2">
                    <span>演练模式（Dry-Run）运行中</span>
                    <v-chip size="x-small" color="info" variant="flat">
                      仅记录审计，绝不真删
                    </v-chip>
                    <v-chip size="x-small" color="info" variant="outlined">
                      监听引擎：{{ cascadeWatcherLabel }} · 受监控目录 {{ cascadeStatus.watched_dirs_count ?? 0 }} 个
                    </v-chip>
                  </div>
                  <div class="text-caption mt-1">
                    收到删除事件时仅生成计划并写入审计日志，绝不删除本地硬链、副文件、目录或网盘源文件。确认演练日志符合预期后再关闭演练模式。
                  </div>
                </div>
                <v-btn
                  size="x-small"
                  variant="text"
                  prepend-icon="mdi-refresh"
                  :loading="loadingCascadeStatus"
                  @click="fetchCascadeStatus"
                >
                  刷新状态
                </v-btn>
              </div>
            </v-alert>

            <!-- 状态 4：已启用实删（区分 115 回收站保护 / 永久删除警示） -->
            <v-alert
              v-else
              :type="cascadeBannerRecycle ? 'success' : 'warning'"
              variant="tonal"
              rounded="lg"
              density="compact"
              border="start"
            >
              <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                <div class="ph-min-w-0">
                  <div class="d-flex flex-wrap align-center ga-2 font-weight-bold text-body-2">
                    <span>
                      {{
                        cascadeBannerRecycle
                          ? "已启用实删模式（115 回收站保护）"
                          : "已启用实删模式（永久删除警示）"
                      }}
                    </span>
                    <v-chip
                      size="x-small"
                      :color="cascadeBannerRecycle ? 'success' : 'warning'"
                      variant="flat"
                    >
                      {{ cascadeBannerRecycle ? "网盘文件进回收站" : "网盘文件永久删除" }}
                    </v-chip>
                    <v-chip
                      size="x-small"
                      :color="cascadeStatus.watcher_running ? 'success' : 'default'"
                      variant="outlined"
                    >
                      监听引擎：{{ cascadeWatcherLabel }} · 受监控目录 {{ cascadeStatus.watched_dirs_count ?? 0 }} 个
                    </v-chip>
                  </div>
                  <div class="text-caption mt-1">
                    <template v-if="cascadeBannerRecycle">
                      删除本地 STRM / 硬链或 Emby 媒体项时，将同步清理关联文件并将网盘源文件移入回收站，可在 115 回收站找回。
                    </template>
                    <template v-else>
                      高危提示：当前已关闭网盘回收站保护，触发级联删除将直接永久删除网盘源文件，无法恢复！
                    </template>
                  </div>
                </div>
                <v-btn
                  size="x-small"
                  variant="text"
                  prepend-icon="mdi-refresh"
                  :loading="loadingCascadeStatus"
                  @click="fetchCascadeStatus"
                >
                  刷新状态
                </v-btn>
              </div>
            </v-alert>

            <!-- 审计统计摘要条 -->
            <div v-if="cascadeStatusLoaded" class="d-flex flex-wrap align-center ga-2 mt-2 px-1 text-caption text-medium-emphasis">
              <span>累计审计 {{ cascadeStatus.stats?.total ?? 0 }} 条：</span>
              <v-chip size="x-small" density="compact" color="info" variant="tonal">
                演练 {{ cascadeStatus.stats?.planned ?? 0 }}
              </v-chip>
              <v-chip size="x-small" density="compact" color="success" variant="tonal">
                成功 {{ cascadeStatus.stats?.succeeded ?? 0 }}
              </v-chip>
              <v-chip size="x-small" density="compact" color="warning" variant="tonal">
                拦截 {{ cascadeStatus.stats?.blocked ?? 0 }}
              </v-chip>
              <v-chip
                v-if="(cascadeStatus.stats?.circuit_open ?? 0) > 0"
                size="x-small"
                density="compact"
                color="error"
                variant="tonal"
              >
                熔断 {{ cascadeStatus.stats.circuit_open }}
              </v-chip>
              <v-chip
                v-if="(cascadeStatus.stats?.failed ?? 0) > 0"
                size="x-small"
                density="compact"
                color="error"
                variant="tonal"
              >
                失败 {{ cascadeStatus.stats.failed }}
              </v-chip>
            </div>
          </div>

          <!-- 核心配置区：开关与安全护栏 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <div>
                <span>核心开关与删除保护</span>
                <span class="ph-section-hint ml-2">默认开启演练模式与回收站保护，层层兜底防误删</span>
              </div>
              <v-chip
                size="x-small"
                density="compact"
                :color="!form.cascade_delete.enabled ? 'default' : form.cascade_delete.dry_run ? 'info' : form.cascade_delete.to_recycle ? 'success' : 'warning'"
                variant="tonal"
              >
                {{
                  !form.cascade_delete.enabled
                    ? "表单：未启用"
                    : form.cascade_delete.dry_run
                      ? "表单：演练模式"
                      : form.cascade_delete.to_recycle
                        ? "表单：实删（进回收站）"
                        : "表单：实删（永久删除）"
                }}
              </v-chip>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">启用级联删除</div>
                <div class="ph-switch-row__desc">
                  在 Emby 删除媒体或删除本地 STRM / 硬链文件时，自动联动清理关联硬链、副文件、空目录及网盘源文件
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.cascade_delete.enabled"
                  color="primary"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title d-flex align-center ga-2">
                  <span>Dry-Run 安全演练模式</span>
                  <v-chip size="x-small" density="compact" color="info" variant="tonal">
                    推荐首次开启
                  </v-chip>
                </div>
                <div class="ph-switch-row__desc">
                  开启后仅计算清理计划并写入审计日志，绝不执行真实删除；确认日志无误后再关闭以进入实删模式
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="form.cascade_delete.dry_run"
                  color="info"
                  density="compact"
                  inset
                  hide-details
                />
              </div>
            </div>

            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title d-flex align-center ga-2">
                  <span>网盘删除优先移入回收站</span>
                  <v-chip
                    size="x-small"
                    density="compact"
                    :color="form.cascade_delete.to_recycle ? 'success' : 'error'"
                    variant="tonal"
                  >
                    {{ form.cascade_delete.to_recycle ? "安全保护已开启" : "高危：永久删除" }}
                  </v-chip>
                </div>
                <div class="ph-switch-row__desc">
                  开启后删除 115 网盘源文件时先移入回收站以便误删找回；关闭后将直接永久删除，不可撤销
                </div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  :model-value="form.cascade_delete.to_recycle"
                  color="success"
                  density="compact"
                  inset
                  hide-details
                  @update:model-value="onToggleCascadeRecycle"
                />
              </div>
            </div>

            <v-divider class="my-2" />

            <v-row dense>
              <v-col cols="12" sm="6">
                <div class="ph-switch-row">
                  <div class="ph-switch-row__text">
                    <div class="ph-switch-row__title">Emby 删除事件入口</div>
                    <div class="ph-switch-row__desc">接收 Emby Webhook 媒体删除事件并触发级联清理</div>
                  </div>
                  <div class="ph-switch-row__control">
                    <v-switch
                      v-model="form.cascade_delete.emby_enabled"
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
                    <div class="ph-switch-row__title">文件系统删除监听入口</div>
                    <div class="ph-switch-row__desc">通过 watchdog（或轮询降级）监听本地 STRM 与硬链删除</div>
                  </div>
                  <div class="ph-switch-row__control">
                    <v-switch
                      v-model="form.cascade_delete.watchdog_enabled"
                      color="primary"
                      density="compact"
                      inset
                      hide-details
                    />
                  </div>
                </div>
              </v-col>
            </v-row>
          </div>

          <!-- 目录范围与熔断护栏 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <div>
                <span>监控目录范围、根目录保护与批量熔断</span>
                <span class="ph-section-hint ml-2">精确限定硬链检索范围并防止批量误删</span>
              </div>
            </div>

            <!-- 关联硬链接根目录列表 -->
            <div class="mb-4">
              <div class="ph-field-label d-flex align-center justify-space-between">
                <span>关联硬链接根目录列表（hardlink_roots）</span>
                <span class="text-caption text-medium-emphasis">用于查找与 STRM 同源或互为硬链的本地媒体目录</span>
              </div>
              <div class="d-flex flex-column flex-sm-row align-stretch align-sm-center ga-2 mb-2">
                <v-text-field
                  v-model="cascadeHardlinkInput"
                  placeholder="输入本地绝对路径，例如 /media/library，按回车添加"
                  density="compact"
                  variant="outlined"
                  hide-details
                  class="flex-grow-1"
                  @keydown.enter.prevent="addCascadeHardlinkRoot"
                />
                <div class="d-flex align-center ga-1 flex-shrink-0">
                  <v-btn
                    size="small"
                    color="primary"
                    variant="tonal"
                    prepend-icon="mdi-plus"
                    :disabled="!cascadeHardlinkInput.trim()"
                    @click="addCascadeHardlinkRoot"
                  >
                    添加
                  </v-btn>
                  <v-btn
                    size="small"
                    color="primary"
                    variant="outlined"
                    prepend-icon="mdi-folder-search-outline"
                    @click="openDirPicker('cascade_hardlink_root')"
                  >
                    浏览目录
                  </v-btn>
                </div>
              </div>
              <div v-if="form.cascade_delete.hardlink_roots.length" class="d-flex flex-wrap ga-2">
                <v-chip
                  v-for="(rootPath, idx) in form.cascade_delete.hardlink_roots"
                  :key="`hl-${idx}-${rootPath}`"
                  size="small"
                  color="primary"
                  variant="tonal"
                  prepend-icon="mdi-folder-symlink-outline"
                  closable
                  @click:close="removeCascadeHardlinkRoot(idx)"
                >
                  {{ rootPath }}
                </v-chip>
              </div>
              <div v-else class="text-caption text-medium-emphasis">
                暂未配置硬链接根目录；若未配置，将仅处理 STRM 映射目录内的文件。
              </div>
            </div>

            <v-divider class="my-3" />

            <!-- 根目录保护白名单 -->
            <div class="mb-4">
              <div class="ph-field-label d-flex align-center justify-space-between">
                <span>根目录保护白名单（protected_roots）</span>
                <span class="text-caption text-medium-emphasis">白名单中的根目录本身绝不会被删除或当作空目录清理</span>
              </div>

              <!-- 自动只读受保护目录（系统根 + STRM 映射根目录） -->
              <div class="ph-protected-readonly mb-2">
                <div class="text-caption text-medium-emphasis mb-1 d-flex align-center ga-1">
                  <v-icon icon="mdi-shield-lock-outline" size="14" color="success" />
                  <span>系统与 STRM 映射自动保护（只读）：</span>
                </div>
                <div class="d-flex flex-wrap ga-1">
                  <v-chip
                    v-for="autoRoot in autoProtectedRoots"
                    :key="`auto-prot-${autoRoot.path}`"
                    size="x-small"
                    density="compact"
                    color="success"
                    variant="tonal"
                    prepend-icon="mdi-lock-outline"
                    :title="autoRoot.reason"
                  >
                    {{ autoRoot.path }}
                    <span class="ml-1 opacity-70">({{ autoRoot.tag }})</span>
                  </v-chip>
                </div>
              </div>

              <!-- 用户自定义保护目录 -->
              <div class="d-flex flex-column flex-sm-row align-stretch align-sm-center ga-2 mb-2">
                <v-text-field
                  v-model="cascadeProtectedInput"
                  placeholder="追加自定义保护根目录，例如 /media/keep，按回车添加"
                  density="compact"
                  variant="outlined"
                  hide-details
                  class="flex-grow-1"
                  @keydown.enter.prevent="addCascadeProtectedRoot"
                />
                <div class="d-flex align-center ga-1 flex-shrink-0">
                  <v-btn
                    size="small"
                    color="success"
                    variant="tonal"
                    prepend-icon="mdi-plus"
                    :disabled="!cascadeProtectedInput.trim()"
                    @click="addCascadeProtectedRoot"
                  >
                    追加保护
                  </v-btn>
                  <v-btn
                    size="small"
                    color="success"
                    variant="outlined"
                    prepend-icon="mdi-folder-search-outline"
                    @click="openDirPicker('cascade_protected_root')"
                  >
                    浏览目录
                  </v-btn>
                </div>
              </div>
              <div v-if="form.cascade_delete.protected_roots.length" class="d-flex flex-wrap ga-2">
                <v-chip
                  v-for="(protPath, idx) in form.cascade_delete.protected_roots"
                  :key="`prot-${idx}-${protPath}`"
                  size="small"
                  color="success"
                  variant="outlined"
                  prepend-icon="mdi-shield-check-outline"
                  closable
                  @click:close="removeCascadeProtectedRoot(idx)"
                >
                  {{ protPath }}
                </v-chip>
              </div>
              <div v-else class="text-caption text-medium-emphasis">
                未追加额外自定义保护目录，系统与 STRM 根目录保护已默认生效。
              </div>
            </div>

            <v-divider class="my-3" />

            <!-- 批量熔断阈值 -->
            <div class="ph-field-label">批量删除熔断阈值</div>
            <v-row dense>
              <v-col cols="12" sm="6">
                <v-text-field
                  v-model.number="form.cascade_delete.circuit_window_seconds"
                  label="熔断滑动时间窗（秒，最小 10）"
                  type="number"
                  min="10"
                  max="86400"
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                  hint="统计连续删除次数的时间窗口长度，默认 300 秒"
                  persistent-hint
                />
              </v-col>
              <v-col cols="12" sm="6">
                <v-text-field
                  v-model.number="form.cascade_delete.max_batch_delete"
                  label="窗口最大删除数（条，最小 1）"
                  type="number"
                  min="1"
                  max="1000"
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                  hint="时间窗内达到该次数立即熔断暂停，防止批量误删"
                  persistent-hint
                />
              </v-col>
            </v-row>
          </div>

          <!-- 内置「安全演练（Dry-Run）」体验工具卡片 -->
          <div class="ph-section-card">
            <div class="ph-section-title">
              <div class="d-flex align-center ga-2">
                <v-icon icon="mdi-flask-outline" size="18" color="info" />
                <span>安全演练（Dry-Run）体验工具</span>
              </div>
              <v-chip size="x-small" density="compact" color="info" variant="tonal">
                只读模拟 · 零风险
              </v-chip>
            </div>

            <div class="text-caption text-medium-emphasis mb-2">
              输入任意本地 <code>.strm</code> 或硬链接媒体文件路径，实时模拟级联删除执行计划，不会触碰任何磁盘或网盘数据。
            </div>

            <!-- 从已有 STRM 映射快捷填入前缀 -->
            <div v-if="strmMappingLocalPaths.length" class="d-flex flex-wrap align-center ga-1 mb-2">
              <span class="text-caption text-medium-emphasis mr-1">快捷填入映射目录：</span>
              <v-chip
                v-for="mp in strmMappingLocalPaths"
                :key="`dry-prefix-${mp}`"
                size="x-small"
                density="compact"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-folder-outline"
                class="cursor-pointer"
                @click="fillDryRunPrefix(mp)"
              >
                {{ mp }}
              </v-chip>
            </div>

            <div class="d-flex flex-column flex-sm-row align-stretch align-sm-center ga-2">
              <v-text-field
                v-model="cascadeDryRun.path"
                label="待演练的本地 .strm 或硬链文件路径"
                placeholder="例如：/media/strm/115/电影/示例电影 (2024)/示例电影.strm"
                density="compact"
                variant="outlined"
                clearable
                hide-details
                class="flex-grow-1"
                @keydown.enter.prevent="runCascadeDryRun"
              />
              <v-btn
                color="info"
                variant="flat"
                size="small"
                prepend-icon="mdi-play-circle-outline"
                :loading="cascadeDryRun.loading"
                :disabled="!String(cascadeDryRun.path || '').trim()"
                class="flex-shrink-0"
                @click="runCascadeDryRun"
              >
                模拟演练
              </v-btn>
            </div>

            <!-- 演练结果清单卡片 -->
            <div v-if="cascadeDryRun.result" class="ph-dryrun-result mt-3">
              <!-- 结果摘要头 -->
              <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-2">
                <div class="d-flex flex-wrap align-center ga-2">
                  <v-chip
                    size="small"
                    :color="dryRunSummaryBadge.color"
                    variant="flat"
                    :prepend-icon="dryRunSummaryBadge.icon"
                  >
                    {{ dryRunSummaryBadge.label }}
                  </v-chip>
                  <v-chip
                    v-if="cascadeDryRun.result.status"
                    size="x-small"
                    :color="getCascadeStatusMeta(cascadeDryRun.result.status).color"
                    variant="tonal"
                  >
                    状态：{{ getCascadeStatusMeta(cascadeDryRun.result.status).label }}
                  </v-chip>
                </div>
                <v-btn
                  size="x-small"
                  variant="text"
                  prepend-icon="mdi-close"
                  @click="cascadeDryRun.result = null"
                >
                  清空结果
                </v-btn>
              </div>

              <div v-if="cascadeDryRun.result.message" class="text-caption mb-2">
                {{ cascadeDryRun.result.message }}
              </div>

              <div v-if="dryRunMappedPath" class="text-caption text-medium-emphasis mb-2">
                映射后本地路径：<code class="ph-mono-code">{{ dryRunMappedPath }}</code>
              </div>

              <!-- 命中保护 / 拦截原因（醒目展示） -->
              <v-alert
                v-if="dryRunBlockedReasons.length"
                type="warning"
                variant="tonal"
                density="compact"
                rounded="lg"
                class="mb-3 text-caption"
              >
                <div class="font-weight-bold mb-1">命中安全保护 / 拦截原因：</div>
                <ul class="pl-4 mb-0">
                  <li v-for="(reason, rIdx) in dryRunBlockedReasons" :key="`br-${rIdx}`">
                    {{ reason }}
                  </li>
                </ul>
              </v-alert>

              <v-row dense>
                <!-- 1. 匹配资产与网盘源文件 -->
                <v-col cols="12" md="6">
                  <div class="ph-dryrun-group">
                    <div class="ph-dryrun-group__head">
                      <span><v-icon icon="mdi-cloud-remove-outline" size="15" class="mr-1" />将删除的网盘源文件</span>
                      <v-chip
                        v-if="dryRunCloudFile"
                        size="x-small"
                        density="compact"
                        :color="dryRunCloudToRecycle ? 'success' : 'error'"
                        variant="tonal"
                      >
                        {{ dryRunCloudToRecycle ? "移入回收站" : "永久删除" }}
                      </v-chip>
                    </div>
                    <div v-if="dryRunCloudFile" class="text-caption">
                      <div class="ph-mono-code mb-1">
                        {{ dryRunCloudFile.remote_path || dryRunCloudFile.cloud_path || dryRunCloudFile.path || dryRunCloudFile.file_name || "已匹配网盘文件" }}
                      </div>
                      <div class="text-medium-emphasis">
                        <span v-if="dryRunCloudFile.provider">网盘：{{ dryRunCloudFile.provider }}</span>
                        <span v-if="dryRunCloudFile.file_id || dryRunCloudFile.cloud_file_id" class="ml-2">
                          ID：{{ dryRunCloudFile.file_id || dryRunCloudFile.cloud_file_id }}
                        </span>
                        <span v-if="dryRunCloudFile.size" class="ml-2">
                          大小：{{ formatBytes(dryRunCloudFile.size) }}
                        </span>
                      </div>
                    </div>
                    <div v-else class="text-caption text-medium-emphasis">
                      {{ dryRunMatchedAsset ? "已匹配资产，无待删除网盘源文件" : "未命中数据库媒体资产索引，不会删除网盘文件" }}
                    </div>
                  </div>
                </v-col>

                <!-- 2. 将清理的关联硬链接 -->
                <v-col cols="12" md="6">
                  <div class="ph-dryrun-group">
                    <div class="ph-dryrun-group__head">
                      <span><v-icon icon="mdi-link-variant-remove" size="15" class="mr-1" />将清理的关联硬链接</span>
                      <v-chip size="x-small" density="compact" variant="tonal">
                        {{ dryRunHardlinks.length }} 项
                      </v-chip>
                    </div>
                    <ul v-if="dryRunHardlinks.length" class="ph-dryrun-list">
                      <li v-for="(item, idx) in dryRunHardlinks" :key="`hl-res-${idx}`">{{ item }}</li>
                    </ul>
                    <div v-else class="text-caption text-medium-emphasis">无待清理关联硬链接</div>
                  </div>
                </v-col>

                <!-- 3. 将清理的同主名副文件 -->
                <v-col cols="12" md="6">
                  <div class="ph-dryrun-group">
                    <div class="ph-dryrun-group__head">
                      <span><v-icon icon="mdi-subtitles-outline" size="15" class="mr-1" />将清理的同主名副文件</span>
                      <v-chip size="x-small" density="compact" variant="tonal">
                        {{ dryRunSidecars.length }} 项
                      </v-chip>
                    </div>
                    <ul v-if="dryRunSidecars.length" class="ph-dryrun-list">
                      <li v-for="(item, idx) in dryRunSidecars" :key="`sc-res-${idx}`">{{ item }}</li>
                    </ul>
                    <div v-else class="text-caption text-medium-emphasis">无待清理副文件</div>
                  </div>
                </v-col>

                <!-- 4. 将清理的空目录与孤立元数据 -->
                <v-col cols="12" md="6">
                  <div class="ph-dryrun-group">
                    <div class="ph-dryrun-group__head">
                      <span><v-icon icon="mdi-folder-remove-outline" size="15" class="mr-1" />将清理的空目录 / 孤立元数据</span>
                      <v-chip size="x-small" density="compact" variant="tonal">
                        {{ dryRunEmptyDirs.length + dryRunOrphanMeta.length }} 项
                      </v-chip>
                    </div>
                    <template v-if="dryRunEmptyDirs.length || dryRunOrphanMeta.length">
                      <ul v-if="dryRunEmptyDirs.length" class="ph-dryrun-list">
                        <li v-for="(item, idx) in dryRunEmptyDirs" :key="`dir-res-${idx}`">[空目录] {{ item }}</li>
                      </ul>
                      <ul v-if="dryRunOrphanMeta.length" class="ph-dryrun-list mt-1">
                        <li v-for="(item, idx) in dryRunOrphanMeta" :key="`meta-res-${idx}`">[孤立元数据] {{ item }}</li>
                      </ul>
                    </template>
                    <div v-else class="text-caption text-medium-emphasis">无待清理空目录或孤立元数据</div>
                  </div>
                </v-col>
              </v-row>
            </div>
          </div>

          <!-- 可折叠高级设置 -->
          <v-expansion-panels v-model="advPanels.cascade_delete" variant="accordion" class="ph-advanced-panels mt-3">
            <v-expansion-panel value="adv">
              <v-expansion-panel-title class="ph-adv-title">
                <v-icon icon="mdi-tune-variant" size="16" class="mr-2 text-medium-emphasis" />
                高级设置（Webhook 接入、路径映射、冷却/轮询参数与副文件/空目录清理策略）
              </v-expansion-panel-title>
              <v-expansion-panel-text class="pt-3">
                <!-- Emby Webhook 接入 -->
                <div class="ph-adv-group-label">Emby Webhook 独立接收入口与鉴权</div>
                <v-row dense class="mb-3">
                  <v-col cols="12">
                    <div class="ph-strm-preview">
                      <span class="ph-strm-preview__label">Webhook 接收地址</span>
                      <code class="ph-strm-preview__url flex-grow-1">{{ cascadeWebhookUrl }}</code>
                      <v-btn
                        size="x-small"
                        color="primary"
                        variant="tonal"
                        prepend-icon="mdi-content-copy"
                        @click="copyCascadeWebhookUrl"
                      >
                        复制地址
                      </v-btn>
                    </div>
                    <div class="text-caption text-medium-emphasis mt-1">
                      在 Emby Webhook 插件中填入上方地址并勾选「媒体库删除（library.deleted）」事件；若配置了密钥，请通过请求头 <code>X-PanHub-Secret</code> 或查询参数 <code>?secret=密钥</code> 传递。
                    </div>
                  </v-col>
                  <v-col cols="12" sm="8">
                    <v-text-field
                      v-model="form.cascade_delete.webhook_secret"
                      label="Webhook 密钥（敏感，推荐配置）"
                      :placeholder="secretPlaceholder('cascade_webhook_secret', form.cascade_delete.webhook_secret)"
                      :type="secretVisible.cascade_webhook_secret ? 'text' : 'password'"
                      :append-inner-icon="secretVisible.cascade_webhook_secret ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      @click:append-inner="secretVisible.cascade_webhook_secret = !secretVisible.cascade_webhook_secret"
                    />
                  </v-col>
                  <v-col cols="12" sm="4" class="d-flex align-center ga-1">
                    <v-btn
                      size="small"
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-key-plus"
                      @click="generateCascadeWebhookSecret"
                    >
                      随机生成密钥
                    </v-btn>
                    <v-btn
                      v-if="form.cascade_delete.webhook_secret && form.cascade_delete.webhook_secret !== '***'"
                      size="small"
                      variant="text"
                      icon="mdi-content-copy"
                      title="复制当前密钥"
                      @click="copyCascadeWebhookSecret"
                    />
                  </v-col>
                  <v-col cols="12">
                    <v-textarea
                      v-model="form.cascade_delete.emby_path_prefix_map"
                      label="Emby 路径前缀映射（每行一条：Emby 看到的路径前缀 => MoviePilot 本地路径前缀）"
                      placeholder="/media/strm-link => /media/strm"
                      rows="2"
                      auto-grow
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <!-- 冷却与轮询参数 -->
                <div class="ph-adv-group-label">防重入冷却与监听参数</div>
                <v-row dense class="mb-3">
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model.number="form.cascade_delete.cooldown_seconds"
                      label="主动删除防重入冷却时间（秒，0-3600）"
                      type="number"
                      min="0"
                      max="3600"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      hint="冷却期内忽略同一路径的重复删除事件，避免循环触发（范围 0-3600 秒）"
                      persistent-hint
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-text-field
                      v-model.number="form.cascade_delete.poll_interval_seconds"
                      label="降级轮询间隔（秒，3-600）"
                      type="number"
                      min="3"
                      max="600"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      hint="当系统不支持 inotify/watchdog 时自动降级轮询的扫描间隔（范围 3-600 秒）"
                      persistent-hint
                    />
                  </v-col>
                </v-row>

                <v-divider class="my-3" />

                <!-- 副文件与空目录清理 -->
                <div class="ph-adv-group-label">副文件、空目录清理与通知</div>
                <v-row dense>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title">清理同主名副文件</div>
                        <div class="ph-switch-row__desc">联动删除与视频同名的字幕、NFO 与海报图片</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.cascade_delete.delete_sidecars"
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
                        <div class="ph-switch-row__title">逐级清理空目录</div>
                        <div class="ph-switch-row__desc">向上递归清理变空的子目录（受根目录保护白名单约束）</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.cascade_delete.delete_empty_dirs"
                          color="primary"
                          density="compact"
                          inset
                          hide-details
                        />
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12">
                    <v-combobox
                      v-model="form.cascade_delete.sidecar_extensions"
                      :items="DEFAULT_SIDECAR_EXTENSIONS"
                      label="副文件扩展名白名单"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                      :disabled="!form.cascade_delete.delete_sidecars"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <div class="ph-switch-row">
                      <div class="ph-switch-row__text">
                        <div class="ph-switch-row__title d-flex align-center ga-1">
                          <span>清理孤立目录级刮削残渣</span>
                          <v-chip size="x-small" density="compact" color="warning" variant="tonal">
                            谨慎开启
                          </v-chip>
                        </div>
                        <div class="ph-switch-row__desc">
                          当目录内已无任何视频/STRM 文件时，清理残留的 fanart/poster/tvshow.nfo 等元数据；多剧集混放目录请保持关闭
                        </div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.cascade_delete.clean_orphan_metadata"
                          color="warning"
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
                        <div class="ph-switch-row__title">熔断与删除告警通知</div>
                        <div class="ph-switch-row__desc">触发批量熔断或重要级联删除事件时发送消息通知</div>
                      </div>
                      <div class="ph-switch-row__control">
                        <v-switch
                          v-model="form.cascade_delete.notify"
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
    <v-dialog v-model="accountDialog.open" max-width="540" scrollable>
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
    <v-dialog v-model="mappingDialog.open" max-width="720" scrollable>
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
    <v-dialog v-model="cookieDialog.open" max-width="580" scrollable>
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

    <!-- 统一二次确认弹窗（删除账号/映射/未保存离开确认） -->
    <ConfirmDialog
      v-model="confirmDialog.open"
      :title="confirmDialog.title"
      :message="confirmDialog.message"
      :warning-text="confirmDialog.warningText"
      :details="confirmDialog.details"
      :confirm-text="confirmDialog.confirmText"
      :cancel-text="confirmDialog.cancelText"
      :color="confirmDialog.color"
      :alert-type="confirmDialog.alertType"
      :icon="confirmDialog.icon"
      :loading="confirmDialog.loading"
      @confirm="executeConfirmAction"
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
  DEFAULT_SIDECAR_EXTENSIONS,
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
  formatTimestamp,
  getCascadeStatusMeta,
  normalizeConfig,
} from "../config/fields.js";
import { copyToClipboard } from "../utils/clipboard.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSnackbar } from "../composables/useSnackbar.js";
import QrLoginDialog from "./dialogs/QrLoginDialog.vue";
import DirectoryPickerDialog from "./dialogs/DirectoryPickerDialog.vue";
import ConfirmDialog from "./dialogs/ConfirmDialog.vue";

const props = defineProps({
  api: { type: Object, required: true },
  initialConfig: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  sourcePluginId: { type: String, default: "" },
  showSwitch: { type: Boolean, default: true },
});

const emit = defineEmits(["save", "close", "switch", "layout"]);

const activeTab = ref("accounts");
const advPanels = reactive({
  strm: [],
  gateway: [],
  search: [],
  charts_notify: [],
  cascade_delete: [],
});
const saving = ref(false);
const showSignSecret = ref(false);
const showRefreshKey = ref(false);
const secretVisible = reactive({
  mediawarp_emby_api_key: false,
  pansou_token: false,
  pansou_password: false,
  douban_frodo_api_key: false,
  webhook_token: false,
  cascade_webhook_secret: false,
});
const maskedFlags = reactive({
  media_refresh_api_key: false,
  mediawarp_emby_api_key: false,
  gateway_sign_secret: false,
  pansou_token: false,
  pansou_password: false,
  douban_frodo_api_key: false,
  webhook_token: false,
  cascade_webhook_secret: false,
});
const jsonDrafts = reactive({
  pansou_headers: "{}",
  pansou_extra_params: "{}",
});
const jsonErrors = reactive({
  pansou_headers: "",
  pansou_extra_params: "",
});

const confirmDialog = reactive({
  open: false,
  title: "确认操作",
  message: "",
  warningText: "",
  details: [],
  confirmText: "确认",
  cancelText: "取消",
  color: "error",
  alertType: "warning",
  icon: "mdi-alert-circle-outline",
  loading: false,
  onConfirm: null,
});

const testingMappingId = ref("");
const testingRefresh = ref(false);
const applyingMediaWarp = ref(false);
const loadingHostEmby = ref(false);

const loadingCascadeStatus = ref(false);
const cascadeStatusLoaded = ref(false);
const resettingBreaker = ref(false);
const cascadeStatus = ref({
  enabled: false,
  dry_run: true,
  to_recycle: true,
  emby_enabled: true,
  watchdog_enabled: true,
  watcher_running: false,
  watcher_backend: "",
  watched_dirs: [],
  watched_dirs_count: 0,
  protected_roots: [],
  circuit_open: false,
  circuit_reason: "",
  circuit_opened_at: null,
  window_seconds: 300,
  window_count: 0,
  max_batch_delete: 10,
  webhook_path: "",
  webhook_secret_configured: false,
  stats: {
    total: 0,
    planned: 0,
    succeeded: 0,
    skipped: 0,
    blocked: 0,
    circuit_open: 0,
    failed: 0,
  },
});
const cascadeHardlinkInput = ref("");
const cascadeProtectedInput = ref("");
const cascadeDryRun = reactive({
  path: "",
  loading: false,
  result: null,
});

const tmdbHostStatus = ref(props.initialConfig?.tmdb_host_status || null);
const hostEmby = ref(props.initialConfig?.host_emby || null);

const form = reactive(normalizeConfig(props.initialConfig));
const savedSnapshot = ref("");

const { snackbar, success, warning, error: showError, info } = useSnackbar();

const {
  accounts: remoteAccounts,
  busyAccountId,
  checkinLoading,
  fetchAccounts,
  importCookie,
  refreshAccount,
  deleteAccount,
  triggerCheckin,
} = useAccounts(() => props.api, () => props.pluginId);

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

const mediaRefreshSummary = computed(() => {
  const srvMap = {
    emby: "Emby",
    jellyfin: "Jellyfin",
    plex: "Plex",
    fnos: "飞牛影视",
    webhook: "Webhook",
  };
  const target = form.media_refresh.webhook_url?.trim()
    ? `${srvMap[form.media_refresh.server_type] || form.media_refresh.server_type} (${form.media_refresh.webhook_url.trim()})`
    : "复用宿主 Emby";
  const modeLabel = form.media_refresh.mode === "full" ? "全量刷新" : "局部路径刷新";
  return `${target} · ${modeLabel}`;
});

function expandStrmAdvanced() {
  advPanels.strm = ["adv"];
}

function validatePublicBaseUrlValue(raw) {
  const val = String(raw || "").trim();
  if (!val) return true;
  if (/\s/.test(val)) {
    return "访问地址不能包含空格";
  }
  if (/\/api\/v1\//i.test(val) || /\/direct-link/i.test(val)) {
    return "只需填写站点根地址，不要包含 /api/v1/... 或 /direct-link 路径";
  }
  try {
    const parsed = new URL(val);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return "必须以 http:// 或 https:// 开头，例如 http://192.0.2.10:3000";
    }
    if (!parsed.hostname) {
      return "访问地址缺少有效的主机名或 IP";
    }
    return true;
  } catch {
    return "请输入合法的 http:// 或 https:// 地址，例如 http://192.0.2.10:3000";
  }
}

function validatePublicBaseUrlRule(val) {
  return validatePublicBaseUrlValue(val);
}

const normalizedPublicBaseUrl = computed(() => {
  const raw = String(form.gateway?.public_base_url || "").trim();
  if (!raw) return "";
  if (validatePublicBaseUrlValue(raw) !== true) return "";
  return raw.replace(/\/+$/, "");
});

const hasEnabledGateway302Mapping = computed(() =>
  form.strm_mappings.some((m) => m.enabled && (m.url_mode || "gateway_302") === "gateway_302"),
);

const showPublicBaseUrlEmptyWarning = computed(
  () =>
    (Boolean(form.gateway?.enabled) || hasEnabledGateway302Mapping.value) &&
    !String(form.gateway?.public_base_url || "").trim(),
);

function fillCurrentOrigin() {
  if (typeof window === "undefined" || !window.location?.origin) {
    warning("无法获取当前浏览器访问地址，请手动填写");
    return;
  }
  const origin = String(window.location.origin).replace(/\/+$/, "");
  form.gateway.public_base_url = origin;
  let isLoopback = false;
  try {
    const host = new URL(origin).hostname.toLowerCase();
    isLoopback =
      host === "localhost" ||
      host === "127.0.0.1" ||
      host === "::1" ||
      host === "[::1]" ||
      host === "0.0.0.0";
  } catch {
    isLoopback = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:\d+)?$/i.test(origin);
  }
  if (isLoopback) {
    warning("本机回环/监听地址仅当前主机可访问，其他设备播放请改为局域网地址或公网域名");
  } else {
    success(`已填入当前访问地址：${origin}`);
  }
}

function openConfirm(opts) {
  confirmDialog.title = opts.title || "确认操作";
  confirmDialog.message = opts.message || "";
  confirmDialog.warningText = opts.warningText || "";
  confirmDialog.details = Array.isArray(opts.details) ? opts.details : [];
  confirmDialog.confirmText = opts.confirmText || "确认";
  confirmDialog.cancelText = opts.cancelText || "取消";
  confirmDialog.color = opts.color || "error";
  confirmDialog.alertType = opts.alertType || "warning";
  confirmDialog.icon = opts.icon || "mdi-alert-circle-outline";
  confirmDialog.loading = false;
  confirmDialog.onConfirm = typeof opts.onConfirm === "function" ? opts.onConfirm : null;
  confirmDialog.open = true;
}

async function executeConfirmAction() {
  if (typeof confirmDialog.onConfirm !== "function") {
    confirmDialog.open = false;
    return;
  }
  confirmDialog.loading = true;
  try {
    await confirmDialog.onConfirm();
    confirmDialog.open = false;
  } finally {
    confirmDialog.loading = false;
  }
}

function requestLeave(action) {
  if (!hasUnsavedChanges.value) {
    emit(action);
    return;
  }
  openConfirm({
    title: "存在未保存的配置更改",
    message: action === "switch" ? "切换到状态概览将丢失当前未保存的配置修改，确认离开？" : "关闭配置窗口将丢失当前未保存的修改，确认离开？",
    confirmText: "放弃更改并离开",
    cancelText: "继续编辑",
    color: "warning",
    icon: "mdi-content-save-alert-outline",
    onConfirm: () => {
      emit(action);
    },
  });
}

function validateJsonDraft(key, label) {
  const raw = String(jsonDrafts[key] || "").trim();
  if (!raw) {
    jsonErrors[key] = "";
    return true;
  }
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      jsonErrors[key] = `${label} 必须是 JSON 对象，例如 {"key": "value"}`;
      return false;
    }
    jsonErrors[key] = "";
    return true;
  } catch (err) {
    jsonErrors[key] = `${label} JSON 语法错误：${err.message}`;
    return false;
  }
}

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
  const cd = cfg?.cascade_delete || {};
  maskedFlags.media_refresh_api_key = Boolean(mr.api_key_masked || mr.api_key === "***");
  maskedFlags.mediawarp_emby_api_key = Boolean(mw.emby_api_key_masked || mw.emby_api_key === "***");
  maskedFlags.gateway_sign_secret = Boolean(gw.sign_secret_masked || gw.sign_secret === "***");
  maskedFlags.pansou_token = Boolean(s.pansou_token_masked || s.pansou_token === "***");
  maskedFlags.pansou_password = Boolean(s.pansou_password_masked || s.pansou_password === "***");
  maskedFlags.douban_frodo_api_key = Boolean(
    c.douban_frodo_api_key_masked || c.douban_frodo_api_key === "***",
  );
  maskedFlags.webhook_token = Boolean(n.webhook_token_masked || n.webhook_token === "***");
  maskedFlags.cascade_webhook_secret = Boolean(
    cd.webhook_secret_masked || cd.webhook_secret === "***",
  );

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
  const isLocal =
    target === "mapping_local" ||
    target === "mediawarp_config_dir" ||
    target === "cascade_hardlink_root" ||
    target === "cascade_protected_root";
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
  } else if (dirPicker.target === "mediawarp_config_dir") {
    dirPicker.title = "选择 MediaWarp 本地配置目录";
    dirPicker.initialPath = form.mediawarp.config_dir || "/";
    dirPicker.initialCid = "";
  } else if (target === "cascade_hardlink_root") {
    dirPicker.title = "选择关联硬链接根目录";
    dirPicker.initialPath = cascadeHardlinkInput.value.trim() || "/";
    dirPicker.initialCid = "";
  } else if (target === "cascade_protected_root") {
    dirPicker.title = "选择受保护根目录";
    dirPicker.initialPath = cascadeProtectedInput.value.trim() || "/";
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
  } else if (dirPicker.target === "cascade_hardlink_root") {
    appendUniqueLocalRoot(form.cascade_delete.hardlink_roots, path, "硬链接根目录");
  } else if (dirPicker.target === "cascade_protected_root") {
    appendUniqueLocalRoot(form.cascade_delete.protected_roots, path, "保护根目录");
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

function handleRemoveAccount(idx, acc) {
  const accName = acc?.name || acc?.id || "未命名账号";
  const refs = [];
  form.strm_mappings.forEach((m) => {
    if (m.account_id === acc.id) {
      refs.push(`STRM 映射：${m.remote_path || "/"} → ${m.local_path || "/"}`);
    }
  });
  if (form.transfer?.default_account_id === acc.id) {
    refs.push("搜索与转存：当前设为默认转存账号");
  }
  const hasRemote = Boolean(remoteAccountInfo(acc.id));
  openConfirm({
    title: "确认删除网盘账号",
    message: `确定要删除账号「${accName}」吗？`,
    warningText: hasRemote
      ? "该账号已在后端保存凭据，删除后将立即从后端移除且不可通过「重置」恢复。"
      : "删除后将从当前配置列表中移除该账号。",
    details: refs.length ? [`以下配置正在引用该账号，删除后需手动调整：`, ...refs] : [],
    confirmText: "确认删除",
    color: "error",
    icon: "mdi-account-remove-outline",
    onConfirm: async () => {
      if (hasRemote) {
        try {
          await deleteAccount(acc.id);
        } catch (err) {
          showError(extractErrorMessage(err, "后端删除账号失败"));
          return;
        }
      }
      const curIdx = form.accounts.findIndex((a) => a.id === acc.id);
      if (curIdx >= 0) {
        form.accounts.splice(curIdx, 1);
      } else if (idx >= 0 && idx < form.accounts.length) {
        form.accounts.splice(idx, 1);
      }
      if (hasRemote) {
        captureSnapshot();
      }
      success(`已移除账号「${accName}」`);
    },
  });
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
      provider: targetAccount?.provider || "p115",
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
  captureSnapshot();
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
  if (!mappingDialog.draft.account_id) {
    showError("请先选择关联的网盘账号");
    return;
  }
  const remotePath = String(mappingDialog.draft.remote_path || "").trim();
  const localPath = String(mappingDialog.draft.local_path || "").trim();
  if (!remotePath || !localPath) {
    showError("请先选择网盘源目录和本地 STRM 输出目录");
    return;
  }
  if (!remotePath.startsWith("/")) {
    showError("网盘源目录必须以 / 开头");
    return;
  }
  if (!localPath.startsWith("/")) {
    showError("本地 STRM 输出目录必须以 / 开头");
    return;
  }
  const cloned = {
    ...mappingDialog.draft,
    remote_path: remotePath,
    local_path: localPath,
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
  const target = form.strm_mappings[idx];
  if (!target) return;
  openConfirm({
    title: "确认删除 STRM 目录映射",
    message: `确定要删除映射「${target.remote_path || "/"} → ${target.local_path || "/"}」吗？`,
    warningText: "仅移除同步配置，不会删除网盘源文件。",
    confirmText: "确认删除",
    color: "error",
    icon: "mdi-folder-remove-outline",
    onConfirm: () => {
      form.strm_mappings.splice(idx, 1);
      success("已移除该目录映射（点击「保存配置」后生效）");
    },
  });
}

async function testMapping(mapping) {
  testingMappingId.value = mapping.id;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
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
    const client = createPanHubClient(props.api, props.pluginId);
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
  if (hasUnsavedChanges.value) {
    warning("当前有未保存配置，请先点击右下角「保存配置」后再点击「应用配置」");
    return;
  }
  applyingMediaWarp.value = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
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

function failValidation(tab, message, options = {}) {
  if (tab) {
    activeTab.value = tab;
    if (options.expandAdv && tab in advPanels) {
      advPanels[tab] = ["adv"];
    }
  }
  throw new Error(message);
}

function assertRange(val, min, max, tab, label, { integer = true, expandAdv = true } = {}) {
  const num = Number(val);
  if (val === "" || val === null || val === undefined || Number.isNaN(num)) {
    failValidation(tab, `${label} 必须是有效数字`, { expandAdv });
  }
  if (min !== null && num < min) {
    failValidation(tab, `${label} 不能小于 ${min}`, { expandAdv });
  }
  if (max !== null && num > max) {
    failValidation(tab, `${label} 不能大于 ${max}`, { expandAdv });
  }
  return integer ? Math.round(num) : num;
}

function buildSavePayload() {
  const payload = JSON.parse(JSON.stringify(form));

  // Tab 2: STRM 映射与同步参数校验
  if (Array.isArray(payload.strm_mappings)) {
    for (let i = 0; i < payload.strm_mappings.length; i += 1) {
      const m = payload.strm_mappings[i];
      if (!m.account_id) {
        failValidation("strm", `第 ${i + 1} 条 STRM 映射未选择关联账号`);
      }
      m.remote_path = String(m.remote_path || "").trim();
      m.local_path = String(m.local_path || "").trim();
      if (!m.remote_path.startsWith("/") || !m.local_path.startsWith("/")) {
        failValidation("strm", `第 ${i + 1} 条 STRM 映射的网盘与本地路径必须以 / 开头`);
      }
    }
  }
  if (payload.sync) {
    payload.sync.concurrency = assertRange(payload.sync.concurrency, 1, 16, "strm", "同步并发任务数");
    payload.sync.timeout_seconds = assertRange(payload.sync.timeout_seconds, 30, null, "strm", "单次同步超时（秒）");
    payload.sync.full_scan_interval_hours = assertRange(
      payload.sync.full_scan_interval_hours,
      1,
      null,
      "strm",
      "全量扫描间隔（小时）",
    );
    if (payload.sync.retry) {
      payload.sync.retry.max_attempts = assertRange(
        payload.sync.retry.max_attempts,
        1,
        10,
        "strm",
        "同步失败重试次数",
      );
    }
  }

  // Tab 3: 302 网关 public_base_url 与 MediaWarp 校验
  if (payload.gateway) {
    const rawBaseUrl = String(payload.gateway.public_base_url || "").trim();
    const baseUrlCheck = validatePublicBaseUrlValue(rawBaseUrl);
    if (baseUrlCheck !== true) {
      failValidation("gateway", `MoviePilot 访问地址无效：${baseUrlCheck}`);
    }
    payload.gateway.public_base_url = rawBaseUrl ? rawBaseUrl.replace(/\/+$/, "") : "";
    payload.gateway.token_ttl_seconds = assertRange(
      payload.gateway.token_ttl_seconds,
      30,
      null,
      "gateway",
      "302 签名 Token 有效期（秒）",
    );
    payload.gateway.cache_max_entries = assertRange(
      payload.gateway.cache_max_entries,
      100,
      null,
      "gateway",
      "302 缓存最大条目数",
    );
  }
  if (payload.mediawarp) {
    const portNum = Number(payload.mediawarp.listen_port);
    const validPort =
      !Number.isNaN(portNum) && portNum >= 1 && portNum <= 65535 ? Math.round(portNum) : 9099;
    payload.mediawarp.managed = true;
    payload.mediawarp.listen_port = validPort;
    payload.mediawarp.emby_server_name = String(payload.mediawarp.emby_server_name || "").trim();
    payload.mediawarp.use_custom_emby = Boolean(payload.mediawarp.use_custom_emby);
    payload.mediawarp.emby_host = String(payload.mediawarp.emby_host || "").trim();
    if (payload.mediawarp.enabled && payload.mediawarp.use_custom_emby) {
      if (!payload.mediawarp.emby_host || !/^https?:\/\/[^/\s]+/i.test(payload.mediawarp.emby_host)) {
        failValidation("gateway", "开启自定义 Emby 覆盖时，请填写有效的 http:// 或 https:// 地址");
      }
    }
    payload.mediawarp.overrides = payload.mediawarp.overrides || {};
    payload.mediawarp.overrides.server = {
      ...(payload.mediawarp.overrides.server || {}),
      port: validPort,
    };
  }

  // Tab 4: 搜索与转存校验
  if (payload.search) {
    payload.search.pansou_url = String(payload.search.pansou_url || "").trim();
    if (payload.search.pansou_enabled) {
      if (!payload.search.pansou_url || !/^https?:\/\/[^/\s]+/i.test(payload.search.pansou_url)) {
        failValidation("search", "启用 PanSou 搜索时，请填写有效的 http:// 或 https:// 服务地址");
      }
    }
    payload.search.pansou_result_limit = assertRange(
      payload.search.pansou_result_limit,
      1,
      200,
      "search",
      "PanSou 单次结果上限",
    );
    payload.search.pansou_timeout_seconds = assertRange(
      payload.search.pansou_timeout_seconds,
      5,
      120,
      "search",
      "PanSou 请求超时（秒）",
    );
    payload.search.tg_max_messages = assertRange(
      payload.search.tg_max_messages,
      1,
      200,
      "search",
      "Telegram 每频道最大抓取条数",
    );
    payload.search.tg_request_interval = assertRange(
      payload.search.tg_request_interval,
      0,
      10,
      "search",
      "Telegram 频道请求间隔（秒）",
      { integer: false },
    );
    payload.search.tg_timeout_seconds = assertRange(
      payload.search.tg_timeout_seconds,
      5,
      60,
      "search",
      "Telegram 请求超时（秒）",
    );
    payload.search.max_results = assertRange(
      payload.search.max_results,
      1,
      500,
      "search",
      "单次搜索最大合并结果数",
    );
    try {
      payload.search.pansou_headers = parseJsonObjectDraft(
        jsonDrafts.pansou_headers,
        "自定义请求头",
      );
      jsonErrors.pansou_headers = "";
    } catch (err) {
      jsonErrors.pansou_headers = err.message;
      failValidation("search", err.message, { expandAdv: true });
    }
    try {
      payload.search.pansou_extra_params = parseJsonObjectDraft(
        jsonDrafts.pansou_extra_params,
        "附加请求参数",
      );
      jsonErrors.pansou_extra_params = "";
    } catch (err) {
      jsonErrors.pansou_extra_params = err.message;
      failValidation("search", err.message, { expandAdv: true });
    }
  }
  if (payload.transfer) {
    payload.transfer.max_concurrent = assertRange(
      payload.transfer.max_concurrent,
      1,
      4,
      "search",
      "最大并发转存数",
    );
  }
  if (payload.subscriptions) {
    const minSize = Number(payload.subscriptions.min_size_mb);
    const maxSize = Number(payload.subscriptions.max_size_mb);
    const normMin = !Number.isNaN(minSize) && minSize > 0 ? minSize : 0;
    const normMax = !Number.isNaN(maxSize) && maxSize > 0 ? maxSize : 0;
    if (normMax > 0 && normMin > normMax) {
      failValidation(
        "charts_notify",
        "订阅体积过滤下限（最小体积）不能大于上限（最大体积）",
        { expandAdv: true },
      );
    }
    payload.subscriptions.min_size_mb = normMin;
    payload.subscriptions.max_size_mb = normMax;
  }

  // Tab 5: 榜单与通知校验
  if (payload.charts) {
    const minRating = Number(payload.charts.min_rating);
    if (Number.isNaN(minRating) || minRating < 0 || minRating > 10) {
      failValidation("charts_notify", "默认最低评分必须在 0 到 10 之间", { expandAdv: true });
    }
    payload.charts.min_rating = Math.min(10, Math.max(0, minRating));
    const yearMin =
      payload.charts.year_min === "" || payload.charts.year_min === null || payload.charts.year_min === undefined
        ? null
        : Number(payload.charts.year_min);
    const yearMax =
      payload.charts.year_max === "" || payload.charts.year_max === null || payload.charts.year_max === undefined
        ? null
        : Number(payload.charts.year_max);
    const normYearMin = yearMin !== null && !Number.isNaN(yearMin) && yearMin > 0 ? yearMin : null;
    const normYearMax = yearMax !== null && !Number.isNaN(yearMax) && yearMax > 0 ? yearMax : null;
    if (normYearMin !== null && normYearMax !== null && normYearMin > normYearMax) {
      failValidation("charts_notify", "默认起始年份不能大于默认截止年份", { expandAdv: true });
    }
    payload.charts.year_min = normYearMin;
    payload.charts.year_max = normYearMax;
    const limit = Number(payload.charts.limit);
    payload.charts.limit = !Number.isNaN(limit) && limit >= 1 ? Math.min(50, Math.round(limit)) : 20;
    delete payload.charts.min_vote;
    delete payload.charts.min_year;
    delete payload.charts.tmdb_api_key;
    delete payload.charts.tmdb_bearer_token;
    delete payload.charts.tmdb_token;
  }

  // Tab 6: 级联删除校验
  if (payload.cascade_delete) {
    payload.cascade_delete.cooldown_seconds = assertRange(
      payload.cascade_delete.cooldown_seconds,
      0,
      3600,
      "cascade_delete",
      "防重入冷却时间（秒）",
      { expandAdv: true },
    );
    payload.cascade_delete.circuit_window_seconds = assertRange(
      payload.cascade_delete.circuit_window_seconds,
      10,
      86400,
      "cascade_delete",
      "熔断滑动时间窗（秒）",
      { expandAdv: false },
    );
    payload.cascade_delete.max_batch_delete = assertRange(
      payload.cascade_delete.max_batch_delete,
      1,
      1000,
      "cascade_delete",
      "窗口最大删除数",
      { expandAdv: false },
    );
    payload.cascade_delete.poll_interval_seconds = assertRange(
      payload.cascade_delete.poll_interval_seconds,
      3,
      600,
      "cascade_delete",
      "降级轮询间隔（秒）",
      { expandAdv: true },
    );
    payload.cascade_delete.hardlink_roots = Array.isArray(payload.cascade_delete.hardlink_roots)
      ? Array.from(
          new Set(
            payload.cascade_delete.hardlink_roots
              .map((p) => String(p || "").trim())
              .filter(Boolean),
          ),
        )
      : [];
    payload.cascade_delete.protected_roots = Array.isArray(payload.cascade_delete.protected_roots)
      ? Array.from(
          new Set(
            payload.cascade_delete.protected_roots
              .map((p) => String(p || "").trim())
              .filter(Boolean),
          ),
        )
      : [];
    payload.cascade_delete.sidecar_extensions = Array.isArray(
      payload.cascade_delete.sidecar_extensions,
    )
      ? Array.from(
          new Set(
            payload.cascade_delete.sidecar_extensions
              .map((ext) => String(ext || "").trim().toLowerCase())
              .filter(Boolean)
              .map((ext) => (ext.startsWith(".") ? ext : `.${ext}`)),
          ),
        )
      : [...DEFAULT_SIDECAR_EXTENSIONS];
    payload.cascade_delete.emby_path_prefix_map = String(
      payload.cascade_delete.emby_path_prefix_map || "",
    ).trim();
    payload.cascade_delete.webhook_secret = String(
      payload.cascade_delete.webhook_secret || "",
    ).trim();
  }

  return payload;
}

// ==================== 级联删除状态、保护与安全演练 ====================

const cascadeBannerMode = computed(() => {
  const st = cascadeStatus.value || {};
  if (st.circuit_open) return "circuit_open";
  const enabled = cascadeStatusLoaded.value ? Boolean(st.enabled) : Boolean(form.cascade_delete.enabled);
  if (!enabled) return "disabled";
  const dryRun = cascadeStatusLoaded.value ? Boolean(st.dry_run) : Boolean(form.cascade_delete.dry_run);
  return dryRun ? "dry_run" : "live";
});

const cascadeBannerRecycle = computed(() => {
  const st = cascadeStatus.value || {};
  return cascadeStatusLoaded.value ? Boolean(st.to_recycle) : Boolean(form.cascade_delete.to_recycle);
});

const cascadeWatcherLabel = computed(() => {
  const st = cascadeStatus.value || {};
  const backend = String(st.watcher_backend || "").trim();
  if (!st.watchdog_enabled) return "未启用文件监听";
  if (st.watcher_running) {
    return backend ? `${backend}（运行中）` : "运行中";
  }
  return backend ? `${backend}（待机）` : "未启动";
});

const strmMappingLocalPaths = computed(() => {
  const seen = new Set();
  const list = [];
  for (const m of form.strm_mappings || []) {
    const p = String(m?.local_path || "").trim();
    if (p && !seen.has(p)) {
      seen.add(p);
      list.push(p);
    }
  }
  return list;
});

const autoProtectedRoots = computed(() => {
  const map = new Map();
  map.set("/", { path: "/", tag: "系统根", reason: "系统根目录永久禁止清理" });
  const userCustomSet = new Set(
    (form.cascade_delete.protected_roots || []).map((p) => String(p || "").trim()),
  );
  for (const p of strmMappingLocalPaths.value) {
    if (!map.has(p)) {
      map.set(p, { path: p, tag: "STRM 映射根", reason: "当前 STRM 映射根目录自动受保护" });
    }
  }
  const backendProtected = Array.isArray(cascadeStatus.value?.protected_roots)
    ? cascadeStatus.value.protected_roots
    : [];
  for (const rawP of backendProtected) {
    const p = String(rawP || "").trim();
    if (p && !map.has(p) && !userCustomSet.has(p)) {
      map.set(p, { path: p, tag: "后端内置保护", reason: "由后端安全策略自动保护" });
    }
  }
  return Array.from(map.values());
});

const cascadeWebhookUrl = computed(() => {
  const pluginId = props.pluginId || "PanHub";
  const rawPath = String(cascadeStatus.value?.webhook_path || "").trim();
  const path =
    rawPath || `/api/v1/plugin/${pluginId}/cascade-delete/webhook/emby`;
  if (/^https?:\/\//i.test(path)) return path;
  let normalizedPath = path.startsWith("/") ? path : `/${path}`;
  if (!normalizedPath.startsWith("/api/")) {
    if (normalizedPath.startsWith("/plugin/")) {
      normalizedPath = `/api/v1${normalizedPath}`;
    } else {
      normalizedPath = `/api/v1/plugin/${pluginId}${normalizedPath}`;
    }
  }
  if (normalizedPublicBaseUrl.value) {
    return `${normalizedPublicBaseUrl.value}${normalizedPath}`;
  }
  if (typeof window !== "undefined" && window.location?.origin) {
    return `${window.location.origin.replace(/\/+$/, "")}${normalizedPath}`;
  }
  return normalizedPath;
});

const dryRunMappedPath = computed(() => {
  const res = cascadeDryRun.result;
  if (!res) return "";
  return String(res.mapped_local_path || res.normalized_path || "").trim();
});

const dryRunMatchedAsset = computed(() => {
  const res = cascadeDryRun.result;
  if (!res) return null;
  const asset = res.matched_asset ?? res.asset;
  if (!asset) return null;
  if (typeof asset === "object" && Object.keys(asset).length === 0) return null;
  return asset;
});

const dryRunBlockedReasons = computed(() => {
  const res = cascadeDryRun.result;
  if (!res) return [];
  const list = Array.isArray(res.blocked_reasons) ? res.blocked_reasons.filter(Boolean) : [];
  if (list.length > 0) return list;
  if (res.status === "blocked" || res.status === "circuit_open") {
    const fallback = [];
    if (res.circuit_open) fallback.push("已触发批量删除熔断保护");
    if (res.protected_root) fallback.push("目标路径命中保护根目录白名单");
    if (res.within_managed_roots === false) fallback.push("目标路径不在受管根目录范围内");
    if (!fallback.length && res.message) fallback.push(String(res.message));
    return fallback;
  }
  return [];
});

const dryRunHardlinks = computed(() => {
  const list = cascadeDryRun.result?.hardlinks;
  return Array.isArray(list) ? list.filter(Boolean) : [];
});

const dryRunSidecars = computed(() => {
  const list = cascadeDryRun.result?.sidecars;
  return Array.isArray(list) ? list.filter(Boolean) : [];
});

const dryRunEmptyDirs = computed(() => {
  const res = cascadeDryRun.result;
  const list = Array.isArray(res?.empty_dirs)
    ? res.empty_dirs
    : Array.isArray(res?.dirs)
      ? res.dirs
      : [];
  return list.filter(Boolean);
});

const dryRunOrphanMeta = computed(() => {
  const list = cascadeDryRun.result?.orphan_metadata;
  return Array.isArray(list) ? list.filter(Boolean) : [];
});

const dryRunCloudFile = computed(() => {
  const res = cascadeDryRun.result;
  const cf = res?.cloud_file ?? res?.cloud_delete;
  if (!cf) return null;
  if (typeof cf === "string") return { remote_path: cf };
  if (typeof cf === "object" && Object.keys(cf).length > 0) return cf;
  return null;
});

const dryRunCloudToRecycle = computed(() => {
  if (typeof dryRunCloudFile.value?.to_recycle === "boolean") {
    return dryRunCloudFile.value.to_recycle;
  }
  return Boolean(form.cascade_delete.to_recycle);
});

const dryRunSummaryBadge = computed(() => {
  const res = cascadeDryRun.result;
  if (!res) return { label: "未演练", color: "default", icon: "mdi-flask-outline" };
  if (dryRunBlockedReasons.value.length > 0 || res.status === "blocked" || res.status === "circuit_open") {
    return { label: "已拦截（安全护栏生效）", color: "warning", icon: "mdi-shield-alert-outline" };
  }
  const hasAnyTarget =
    Boolean(dryRunMatchedAsset.value) ||
    Boolean(dryRunCloudFile.value) ||
    dryRunHardlinks.value.length > 0 ||
    dryRunSidecars.value.length > 0 ||
    dryRunEmptyDirs.value.length > 0 ||
    dryRunOrphanMeta.value.length > 0;
  const wouldExecute =
    typeof res.would_execute === "boolean"
      ? res.would_execute
      : res.status === "planned" && hasAnyTarget;
  if (wouldExecute) {
    return { label: "将执行级联清理", color: "info", icon: "mdi-check-decagram-outline" };
  }
  if (!hasAnyTarget) {
    return { label: "未命中可清理目标", color: "default", icon: "mdi-minus-circle-outline" };
  }
  return { label: "演练完成（无实际动作）", color: "default", icon: "mdi-information-outline" };
});

async function fetchCascadeStatus({ silent = false } = {}) {
  loadingCascadeStatus.value = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.getCascadeDeleteStatus();
    if (data && typeof data === "object") {
      cascadeStatus.value = {
        ...cascadeStatus.value,
        ...data,
        stats: {
          ...cascadeStatus.value.stats,
          ...(data.stats || {}),
        },
      };
      cascadeStatusLoaded.value = true;
    }
  } catch (err) {
    if (!silent) {
      showError(extractErrorMessage(err, "获取级联删除状态失败"));
    }
  } finally {
    loadingCascadeStatus.value = false;
  }
}

function handleResetCascadeBreaker() {
  openConfirm({
    title: "确认解除级联删除熔断？",
    message: "解除熔断后，级联删除将重新开始响应 Emby 与文件系统删除事件。",
    warningText: "请先确认触发熔断的原因已排查完毕（如媒体库误挂载、误批量移动等），避免恢复后继续误删。",
    confirmText: "确认解除熔断",
    cancelText: "暂不解除",
    color: "error",
    alertType: "warning",
    icon: "mdi-shield-refresh-outline",
    onConfirm: async () => {
      resettingBreaker.value = true;
      try {
        const client = createPanHubClient(props.api, props.pluginId);
        const data = await client.resetCascadeBreaker();
        if (data && typeof data === "object") {
          cascadeStatus.value = {
            ...cascadeStatus.value,
            ...data,
            stats: {
              ...cascadeStatus.value.stats,
              ...(data.stats || {}),
            },
          };
          cascadeStatusLoaded.value = true;
        } else {
          await fetchCascadeStatus({ silent: true });
        }
        success("已解除批量熔断暂停状态");
      } catch (err) {
        showError(extractErrorMessage(err, "解除熔断失败"));
      } finally {
        resettingBreaker.value = false;
      }
    },
  });
}

function onToggleCascadeRecycle(val) {
  const next = Boolean(val);
  if (next) {
    form.cascade_delete.to_recycle = true;
    return;
  }
  openConfirm({
    title: "确认关闭网盘回收站保护？",
    message: "关闭「网盘删除优先移入回收站」后，实删模式下触发级联删除将直接永久删除 115 网盘源文件！",
    warningText: "永久删除的网盘文件无法从 115 回收站恢复，强烈建议保持开启回收站保护。",
    details: [
      "如确需永久删除以立即释放网盘空间，请确保已配置根目录保护白名单与合理的熔断阈值。",
      "点击「取消」将保持回收站保护开启。",
    ],
    confirmText: "我已知晓风险，确认关闭",
    cancelText: "取消（保持开启）",
    color: "error",
    alertType: "error",
    icon: "mdi-delete-alert-outline",
    onConfirm: () => {
      form.cascade_delete.to_recycle = false;
      warning("已关闭网盘回收站保护，请谨慎启用实删模式");
    },
  });
}

function appendUniqueLocalRoot(targetList, rawPath, label) {
  const cleaned = String(rawPath || "").trim();
  if (!cleaned) return false;
  if (!cleaned.startsWith("/")) {
    showError(`${label}必须以 / 开头`);
    return false;
  }
  if (targetList.includes(cleaned)) {
    info(`该${label}已在列表中：${cleaned}`);
    return false;
  }
  targetList.push(cleaned);
  return true;
}

function addCascadeHardlinkRoot() {
  if (appendUniqueLocalRoot(form.cascade_delete.hardlink_roots, cascadeHardlinkInput.value, "硬链接根目录")) {
    cascadeHardlinkInput.value = "";
  }
}

function removeCascadeHardlinkRoot(idx) {
  form.cascade_delete.hardlink_roots.splice(idx, 1);
}

function addCascadeProtectedRoot() {
  if (appendUniqueLocalRoot(form.cascade_delete.protected_roots, cascadeProtectedInput.value, "保护根目录")) {
    cascadeProtectedInput.value = "";
  }
}

function removeCascadeProtectedRoot(idx) {
  form.cascade_delete.protected_roots.splice(idx, 1);
}

function fillDryRunPrefix(prefix) {
  const clean = String(prefix || "").replace(/\/+$/, "");
  cascadeDryRun.path = `${clean}/`;
}

async function runCascadeDryRun() {
  const targetPath = String(cascadeDryRun.path || "").trim();
  if (!targetPath) {
    showError("请先输入待演练的本地 .strm 或硬链文件路径");
    return;
  }
  cascadeDryRun.loading = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.dryRunCascadeDelete(targetPath);
    cascadeDryRun.result = data || {};
    success("安全演练完成（未执行任何真实删除）");
  } catch (err) {
    showError(extractErrorMessage(err, "执行安全演练失败"));
  } finally {
    cascadeDryRun.loading = false;
  }
}

async function copyCascadeWebhookUrl() {
  const ok = await copyToClipboard(cascadeWebhookUrl.value);
  if (ok) success("已复制 Emby Webhook 接收地址");
  else showError("复制失败，请手动选中复制");
}

function generateCascadeWebhookSecret() {
  let hex = "";
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  } else {
    hex = Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
  }
  form.cascade_delete.webhook_secret = hex;
  secretVisible.cascade_webhook_secret = true;
  success("已生成随机 Webhook 密钥（记得保存配置生效）");
}

async function copyCascadeWebhookSecret() {
  const val = String(form.cascade_delete.webhook_secret || "").trim();
  if (!val || val === "***") {
    warning("当前密钥处于脱敏状态，无法直接复制");
    return;
  }
  const ok = await copyToClipboard(val);
  if (ok) success("已复制 Webhook 密钥");
  else showError("复制失败，请手动复制");
}

async function handleSave() {
  saving.value = true;
  try {
    const payload = buildSavePayload();
    emit("save", payload);
    // 宿主 save 事件为同步派发，等待 props.initialConfig 回流时自动同步快照；同时提示已提交
    info("配置已提交保存");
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
      fetchCascadeStatus({ silent: true });
    }
  },
  { deep: true },
);

const modalBodyRef = ref(null);

watch(activeTab, (tab) => {
  if (modalBodyRef.value) {
    modalBodyRef.value.scrollTop = 0;
  }
  if (tab === "cascade_delete") {
    fetchCascadeStatus({ silent: true });
  }
});

onMounted(() => {
  syncMaskedAndJsonFromConfig(props.initialConfig);
  captureSnapshot();
  emit("layout", { maxWidth: "1080px" });
  fetchAccounts().catch(() => {});
  fetchConfigMeta();
  fetchCascadeStatus({ silent: true });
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

.ph-url-guide {
  padding: 8px 12px;
  border-radius: 8px;
  background-color: rgba(var(--v-theme-on-surface), 0.03);
  border: 1px dashed rgba(var(--v-border-color), calc(var(--v-border-opacity) * 0.8));
  line-height: 1.55;
}

.ph-strm-preview {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background-color: rgba(var(--v-theme-primary), 0.06);
  border: 1px solid rgba(var(--v-theme-primary), 0.2);
}

.ph-strm-preview__label {
  font-size: 12px;
  font-weight: 600;
  color: rgb(var(--v-theme-primary));
  flex-shrink: 0;
}

.ph-strm-preview__url {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
  color: rgb(var(--v-theme-on-surface));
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

:deep(.panhub-modal-tabs .v-tab) {
  white-space: nowrap;
  flex-shrink: 0;
  padding: 0 12px;
  min-width: auto;
}

.ph-protected-readonly {
  padding: 8px 12px;
  border-radius: 9px;
  background-color: rgba(var(--v-theme-success), 0.05);
  border: 1px dashed rgba(var(--v-theme-success), 0.28);
}

.ph-dryrun-result {
  padding: 12px 14px;
  border-radius: 10px;
  background-color: rgba(var(--v-theme-on-surface), 0.025);
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.ph-dryrun-group {
  height: 100%;
  padding: 10px 12px;
  border-radius: 9px;
  background-color: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-border-color), calc(var(--v-border-opacity) * 0.85));
}

.ph-dryrun-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}

.ph-dryrun-list {
  margin: 0;
  padding-left: 16px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
  max-height: 140px;
  overflow-y: auto;
}

.ph-mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
}

.cursor-pointer {
  cursor: pointer;
}
</style>

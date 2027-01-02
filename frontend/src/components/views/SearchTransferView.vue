<template>
  <div class="ph-page panhub-ui">
    <!-- 简洁单行页头 -->
    <div class="ph-page-header">
      <div class="d-flex flex-wrap align-center ga-2">
        <v-btn v-if="initialSearch" icon="mdi-arrow-left" size="small" variant="tonal"
          title="返回网盘榜单" aria-label="返回网盘榜单" @click="$emit('back')" />
        <h1 ref="heading" tabindex="-1" class="ph-page-title">{{ initialSearch || hasSearched ? '资源搜索结果' : '网盘搜索' }}</h1>
        <span v-if="hasSearched && !searching" class="text-caption text-medium-emphasis" aria-live="polite">
          {{ searchMeta.total }} 条结果（{{ searchMeta.took_ms ?? 0 }}ms）
        </span>
      </div>

      <div class="d-flex align-center ga-2">
        <v-btn
          size="small"
          variant="outlined"
          icon="mdi-broom"
          title="清空搜索缓存"
          aria-label="清空搜索缓存"
          :loading="clearingCache"
          @click="handleClearCache"
        />
        <v-btn size="small" variant="tonal" color="primary" icon="mdi-history"
          :title="historyLabel" :aria-label="historyLabel" @click="openHistoryDialog" />
      </div>
    </div>

    <!-- 单行聚焦搜索栏 + 一行紧凑过滤条 -->
    <div class="ph-card pa-3 mb-4">
      <form class="ph-search-form" role="search" @submit.prevent="handleSearch(1)">
        <v-text-field v-model="searchForm.keyword" aria-label="搜索关键词" placeholder="搜索片名或关键词"
          prepend-inner-icon="mdi-cloud-search-outline" variant="solo-filled" density="compact"
          rounded="pill" flat clearable hide-details class="ph-search-form__input" />
        <div class="ph-search-form__actions">
          <v-btn-toggle v-model="searchForm.media_type" mandatory color="primary" variant="text"
            class="ph-media-toggle" role="group" aria-label="媒体类型">
            <v-btn v-for="kind in mediaKinds" :key="kind.value" :value="kind.value" type="button"
              class="ph-media-toggle__button" height="36" :icon="kind.icon" :title="kind.label" :aria-label="kind.label"
              :aria-pressed="searchForm.media_type === kind.value" />
          </v-btn-toggle>
          <v-btn type="submit" color="primary" variant="tonal" size="small" icon="mdi-magnify"
            class="ph-search-form__submit" title="搜索网盘资源" aria-label="提交网盘资源搜索"
            :loading="searching" :disabled="Boolean(initialSearch) && !optionsLoaded" />
        </div>
      </form>

      <!-- 一行紧凑过滤条：来源、网盘类型、排序 -->
      <div class="ph-compact-filters d-flex flex-wrap align-center justify-space-between ga-3 mt-3 pt-3">
        <div class="d-flex flex-wrap align-center ga-3">
          <!-- 来源 -->
          <div class="d-flex align-center ga-1" role="group" aria-label="搜索来源">
            <span class="text-caption text-medium-emphasis mr-1" aria-hidden="true">来源</span>
            <button
              v-for="src in sourceOptions"
              :key="src.id"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': searchForm.source === src.id }"
              :aria-pressed="searchForm.source === src.id"
              @click="selectSource(src.id)"
            >
              {{ src.label || src.id }}
            </button>
          </div>

          <!-- 网盘类型 -->
          <div class="d-flex align-center ga-1">
            <span class="text-caption text-medium-emphasis mr-1">网盘</span>
            <v-select
              v-model="searchForm.cloud_types"
              :items="cloudTypeOptions"
              item-title="label"
              item-value="value"
              multiple
              density="compact"
              variant="outlined"
              hide-details="auto"
              placeholder="全部网盘"
              style="min-width: 180px; max-width: 280px;"
            >
              <template #selection="{ item, index }">
                <span v-if="index === 0" class="text-caption">{{ item.title }}</span>
                <span v-if="index === 1" class="text-caption text-medium-emphasis ml-1">
                  +{{ searchForm.cloud_types.length - 1 }}
                </span>
              </template>
            </v-select>
          </div>
        </div>

        <div class="d-flex flex-wrap align-center ga-3">
          <!-- 排序 -->
          <div class="d-flex align-center ga-1">
            <span class="text-caption text-medium-emphasis mr-1">排序</span>
            <button
              v-for="opt in sortOptions"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': resultSort === opt.value }"
              @click="resultSort = opt.value"
            >
              {{ opt.label }}
            </button>
          </div>

          <v-switch
            v-model="searchForm.refresh"
            label="实时刷新"
            color="primary"
            density="compact"
            hide-details
            inset
          />
        </div>
      </div>

      <!-- 未绑定账号轻量提示 -->
      <v-alert
        v-if="optionsLoaded && !transferOptions.accounts.length"
        type="info"
        variant="tonal"
        density="compact"
        class="mt-3 text-caption"
      >
        尚未绑定 115 网盘账号，搜索与复制链接可正常使用；如需「预览」和「一键转存」，请先前往「插件配置 → 网盘账号」完成扫码登录。
      </v-alert>

      <!-- 仅在存在源错误时显示告警 -->
      <v-alert
        v-if="hasSearched && searchMeta.errors?.length"
        type="warning"
        variant="tonal"
        density="compact"
        class="mt-3 text-caption"
      >
        <div v-for="(errItem, idx) in searchMeta.errors" :key="idx">
          <strong>{{ errItem.source || "搜索源" }}：</strong>
          {{ errItem.message || errItem.error || String(errItem) }}
        </div>
      </v-alert>
    </div>

    <!-- 搜索中 -->
    <div v-if="searching" class="py-12 text-center">
      <v-progress-circular indeterminate color="primary" size="40" />
      <div class="text-body-2 text-medium-emphasis mt-3">正在聚合检索网盘资源...</div>
    </div>

    <!-- 初始引导态（克制简洁） -->
    <div v-else-if="!hasSearched" class="ph-card pa-10 text-center">
      <v-avatar color="primary" variant="tonal" size="52" class="mb-3">
        <v-icon icon="mdi-cloud-search-outline" size="26" />
      </v-avatar>
      <div class="text-subtitle-1 font-weight-bold mb-1">搜索 PanSou 与 Telegram 网盘资源</div>
      <div class="text-caption text-medium-emphasis">
        {{
          hasAvailableSearchSource
            ? "输入片名即可检索、预览分享目录并一键转存到 115 网盘"
            : "当前尚未启用可用的搜索源，请先前往「插件配置 → 搜索与转存」配置 PanSou 地址或 Telegram 公开频道。"
        }}
      </div>
    </div>

    <!-- 空结果 -->
    <div v-else-if="!sortedResults.length" class="ph-card pa-10 text-center">
      <v-icon icon="mdi-file-search-outline" size="42" color="medium-emphasis" class="mb-2" />
      <div class="text-subtitle-1 font-weight-bold">未找到匹配资源</div>
      <div class="text-caption text-medium-emphasis mt-1">
        请尝试精简片名、放宽网盘筛选或开启「实时刷新」重新检索。
      </div>
    </div>

    <!-- 卡片化结果列表 -->
    <template v-else>
      <template v-for="group in resultGroups" :key="group.kind">
        <div v-if="group.kind === 'invalid'" class="ph-invalid-disclosure" :class="{ 'mt-3': resultGroups.length > 1 }">
          <div class="d-flex align-center ga-2" role="status">
            <v-icon icon="mdi-link-off" size="18" aria-hidden="true" />
            <span v-if="resultGroups.length === 1">
              {{ searchMeta.total > group.items.length ? '当前页' : '当前' }} {{ group.items.length }} 条结果均已失效
            </span>
            <span v-else-if="invalidExpanded">{{ group.items.length }} 条失效链接</span>
            <span v-else>已隐藏 {{ group.items.length }} 条失效链接</span>
          </div>
          <v-btn size="small" variant="text" color="primary"
            :append-icon="invalidExpanded ? 'mdi-chevron-up' : 'mdi-chevron-down'"
            :aria-expanded="invalidExpanded" @click="invalidExpanded = !invalidExpanded">
            {{ invalidExpanded ? '收起' : '展开查看' }}
          </v-btn>
        </div>
      <div v-if="group.kind === 'active' || invalidExpanded" class="d-flex flex-column ga-2"
        :class="{ 'mt-2': group.kind === 'invalid' }" :data-result-list="group.kind">
        <div
          v-for="item in group.items"
          :key="item.id || item.share_url || item.url"
          class="ph-card ph-share-row pa-3 d-flex flex-column flex-md-row align-md-center justify-space-between ga-3"
          :class="{ 'ph-share-row--invalid': isInvalid(item) }"
        >
          <div class="ph-min-w-0 flex-grow-1">
            <!-- 标题 -->
            <div class="text-subtitle-2 font-weight-bold ph-result-title mb-1">
              {{ item.title || "未命名资源" }}
            </div>

            <!-- 关键元信息标签 -->
            <div class="d-flex flex-wrap align-center ga-1 mb-1">
              <v-chip size="x-small" color="info" variant="flat">
                {{ cloudTypeLabel(item.cloud_type || item.resource_type) }}
              </v-chip>
              <v-chip size="x-small" color="primary" variant="tonal">
                {{ item.channel_name || item.channel || item.source_label || item.source || "网盘源" }}
              </v-chip>
              <LinkCheckBadge :verdict="statusFor(item)" />
              <v-chip
                v-if="item.size_text || item.size_bytes"
                size="x-small"
                color="secondary"
                variant="tonal"
              >
                {{ item.size_text || formatBytes(item.size_bytes) }}
              </v-chip>
              <v-chip
                v-for="tag in (item.tags || []).slice(0, 5)"
                :key="tag"
                size="x-small"
                color="teal"
                variant="tonal"
              >
                {{ tag }}
              </v-chip>
              <v-chip
                v-if="item.password"
                size="x-small"
                color="amber-darken-2"
                variant="tonal"
                append-icon="mdi-content-copy"
                class="cursor-pointer"
                @click="copyText(item.password, '提取码')"
              >
                提取码: {{ item.password }}
              </v-chip>
              <span v-if="item.published_at" class="text-caption text-medium-emphasis ml-1">
                {{ formatDateText(item.published_at) }}
              </span>
            </div>
            <div v-if="item.share_url || item.url" class="ph-share-url text-caption text-medium-emphasis" :title="item.share_url || item.url">
              {{ item.share_url || item.url }}
            </div>
            <div v-if="group.kind === 'invalid' && statusFor(item)?.reason" class="text-caption text-medium-emphasis mt-1">
              失效原因：{{ statusFor(item).reason }}
            </div>
          </div>

          <!-- 右侧操作区 -->
          <div class="d-flex flex-wrap align-center ga-2 flex-shrink-0">
            <v-btn
              size="small"
              icon="mdi-content-copy"
              variant="text"
              title="复制分享链接"
              aria-label="复制分享链接"
              :disabled="isInvalid(item)"
              @click="copyText(item.share_url || item.url, '分享链接')"
            />
            <template v-if="isP115Resource(item)">
              <v-btn
                size="small"
                variant="outlined"
                prepend-icon="mdi-file-eye-outline"
                :disabled="isInvalid(item) || !transferOptions.accounts.length"
                :title="isInvalid(item) ? '分享链接已失效' : transferOptions.accounts.length ? '预览分享目录' : '请先绑定 115 网盘账号'"
                @click="openPreviewDialog(item)"
              >
                预览
              </v-btn>
              <v-btn
                size="small"
                variant="flat"
                color="primary"
                prepend-icon="mdi-cloud-download-outline"
                :disabled="isInvalid(item)"
                @click="openTransferDialog(item)"
              >
                一键转存
              </v-btn>
            </template>
            <template v-else>
              <v-btn
                size="small"
                variant="tonal"
                color="secondary"
                prepend-icon="mdi-content-copy"
                :disabled="isInvalid(item)"
                title="当前仅支持 115 网盘一键转存与预览，非 115 资源请复制链接手动转存"
                @click="copyText(item.share_url || item.url, '分享链接')"
              >
                复制链接
              </v-btn>
            </template>
          </div>
        </div>
      </div>
      </template>

      <!-- 分页 -->
      <div v-if="searchTotalPages > 1" class="d-flex justify-center mt-5">
        <v-pagination
          :model-value="searchPage"
          :length="searchTotalPages"
          :total-visible="7"
          density="comfortable"
          @update:model-value="handleSearch"
        />
      </div>
    </template>

    <!-- ==================== 弹窗：转存历史 ==================== -->
    <v-dialog v-model="historyDialogOpen" max-width="920" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="d-flex align-center justify-space-between px-4 py-2">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-history" color="primary" size="20" />
            <span class="text-subtitle-1 font-weight-bold">转存历史</span>
            <v-chip v-if="historyTotal > 0" size="x-small" color="primary" variant="tonal">
              {{ historyTotal }}
            </v-chip>
          </div>
          <div class="d-flex align-center ga-1">
            <v-btn
              size="small"
              icon="mdi-refresh"
              variant="text"
              :loading="historyLoading"
              @click="fetchHistory(historyPage)"
            />
            <v-btn
              size="small"
              icon="mdi-close"
              variant="text"
              @click="historyDialogOpen = false"
            />
          </div>
        </v-card-title>
        <v-divider />

        <div class="px-4 py-2">
          <v-row dense align="center">
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="historyFilters.keyword"
                placeholder="检索标题 / 路径 / 分享码"
                prepend-inner-icon="mdi-magnify"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
                @keyup.enter="fetchHistory(1)"
              />
            </v-col>
            <v-col cols="8" sm="4">
              <v-select
                v-model="historyFilters.status"
                :items="historyStatusOptions"
                placeholder="全部状态"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
                @update:model-value="fetchHistory(1)"
              />
            </v-col>
            <v-col cols="4" sm="2">
              <v-btn
                color="primary"
                variant="tonal"
                size="small"
                block
                :loading="historyLoading"
                @click="fetchHistory(1)"
              >
                筛选
              </v-btn>
            </v-col>
          </v-row>
        </div>

        <v-divider />

        <v-card-text class="pa-0" style="min-height: 280px; max-height: 60vh;">
          <v-progress-linear v-if="historyLoading" indeterminate color="primary" />
          <div v-if="!historyItems.length && !historyLoading" class="pa-10 text-center">
            <v-icon icon="mdi-history" size="40" color="medium-emphasis" class="mb-2" />
            <div class="text-subtitle-2 font-weight-bold">暂无转存记录</div>
          </div>

          <v-list v-else lines="two" class="py-0">
            <template v-for="(rec, idx) in historyItems" :key="rec.id">
              <v-list-item class="py-2 px-4">
                <template #prepend>
                  <v-avatar :color="transferStatusColor(rec.status)" variant="tonal" size="34">
                    <v-icon :icon="transferStatusIcon(rec.status)" size="18" />
                  </v-avatar>
                </template>

                <v-list-item-title class="text-body-2 font-weight-bold d-flex flex-wrap align-center ga-2">
                  <span>{{ rec.title || rec.share_code || "未命名转存" }}</span>
                  <v-chip size="x-small" :color="transferStatusColor(rec.status)" variant="tonal">
                    {{ transferStatusLabel(rec.status, rec.duplicate) }}
                  </v-chip>
                  <v-chip size="x-small" variant="outlined">
                    {{ cloudTypeLabel(rec.resource_type || rec.provider) }}
                  </v-chip>
                </v-list-item-title>

                <v-list-item-subtitle class="mt-1 text-caption">
                  <span>目录：{{ rec.target_path || "/" }}</span>
                  <span v-if="rec.file_count" class="ml-3">{{ rec.file_count }} 项</span>
                  <span v-if="rec.total_size" class="ml-3">{{ formatBytes(rec.total_size) }}</span>
                  <span class="ml-3">{{ formatTimestamp(rec.created_at) }}</span>
                  <div v-if="rec.error_message" class="text-error mt-1">
                    {{ rec.error_message }}
                  </div>
                </v-list-item-subtitle>

                <template #append>
                  <div class="d-flex align-center ga-1">
                    <v-btn
                      v-if="rec.status === 'failed'"
                      size="x-small"
                      variant="tonal"
                      color="warning"
                      prepend-icon="mdi-replay"
                      :loading="retryingId === rec.id"
                      @click="handleRetryTransfer(rec)"
                    >
                      重试
                    </v-btn>
                    <v-btn
                      size="x-small"
                      icon="mdi-delete-outline"
                      variant="text"
                      color="error"
                      title="删除记录"
                      :loading="deletingHistoryId === rec.id"
                      @click="requestDeleteHistory(rec)"
                    />
                  </div>
                </template>
              </v-list-item>
              <v-divider v-if="idx < historyItems.length - 1" />
            </template>
          </v-list>
        </v-card-text>

        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-pagination
            v-if="historyTotalPages > 1"
            v-model="historyPage"
            :length="historyTotalPages"
            :total-visible="5"
            density="compact"
            @update:model-value="fetchHistory"
          />
          <v-spacer />
          <v-btn variant="text" size="small" @click="historyDialogOpen = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：分享文件预览 ==================== -->
    <v-dialog v-model="previewDialog.open" max-width="700">
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <span>分享文件预览</span>
          <v-chip v-if="previewDialog.data?.share_code" size="x-small" variant="tonal" color="primary">
            {{ previewDialog.data.share_code }}
          </v-chip>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <div v-if="previewDialog.loading" class="py-8 text-center">
            <v-progress-circular indeterminate color="primary" />
            <div class="text-caption text-medium-emphasis mt-2">正在解析网盘分享快照...</div>
          </div>
          <v-alert v-else-if="previewDialog.error" type="error" variant="tonal" density="compact">
            {{ previewDialog.error }}
          </v-alert>
          <div v-else-if="previewDialog.data">
            <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-3">
              <div class="text-subtitle-2 font-weight-bold">
                {{ previewDialog.data.title || previewDialog.item?.title || "分享内容" }}
              </div>
              <v-chip size="x-small" color="info" variant="tonal">
                共 {{ previewDialog.data.files?.length || 0 }} 项 ·
                {{ formatBytes(previewDialog.data.total_size) }}
              </v-chip>
            </div>

            <v-list
              v-if="previewDialog.data.files?.length"
              density="compact"
              class="border rounded-lg"
              style="max-height: 340px; overflow-y: auto;"
            >
              <v-list-item
                v-for="f in previewDialog.data.files"
                :key="f.file_id || f.name"
                :prepend-icon="f.is_dir ? 'mdi-folder-outline' : 'mdi-file-video-outline'"
              >
                <v-list-item-title class="text-body-2">{{ f.name }}</v-list-item-title>
                <template #append>
                  <span class="text-caption text-medium-emphasis">
                    {{ f.is_dir ? "目录" : formatBytes(f.size_bytes ?? f.size) }}
                  </span>
                </template>
              </v-list-item>
            </v-list>
            <div v-else class="text-caption text-medium-emphasis py-4 text-center">
              分享快照为空
            </div>
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="previewDialog.open = false">关闭</v-btn>
          <v-btn
            v-if="previewDialog.item"
            color="primary"
            variant="flat"
            size="small"
            prepend-icon="mdi-cloud-download-outline"
            :disabled="isInvalid(previewDialog.item)"
            @click="switchPreviewToTransfer"
          >
            立即转存
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：一键转存 ==================== -->
    <v-dialog v-model="transferDialog.open" max-width="680" scrollable aria-label="一键转存到网盘">
      <v-card rounded="xl" class="panhub-ui ph-transfer-dialog">
        <v-card-title class="ph-transfer-dialog__header text-subtitle-1 font-weight-bold d-flex align-center justify-space-between">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-cloud-download-outline" color="primary" size="20" />
            <span>一键转存到网盘</span>
          </div>
          <v-btn icon="mdi-close" variant="text" size="small" aria-label="关闭转存弹窗" @click="transferDialog.open = false" />
        </v-card-title>
        <v-divider />
        <v-card-text class="ph-transfer-dialog__body">
          <v-alert
            v-if="!transferOptions.accounts.length"
            type="warning"
            variant="tonal"
            density="compact"
            class="mb-3 text-caption"
          >
            尚未绑定网盘账号，请先在「插件配置 → 网盘账号」完成 115 扫码登录后再执行转存。
          </v-alert>

          <v-alert v-if="isInvalid(transferDialog.form)" type="error" variant="tonal" density="compact" class="mb-3">
            {{ statusFor(transferDialog.form).reason || '分享链接已失效' }}，无法转存。
          </v-alert>
          <v-alert
            v-if="transferDialog.result"
            :type="transferDialog.result.type"
            variant="tonal"
            density="compact"
            class="mb-3 text-caption"
          >
            {{ transferDialog.result.message }}
          </v-alert>

          <v-row dense class="ph-transfer-dialog__grid">
            <v-col cols="12">
              <div class="ph-transfer-label">资源标题</div>
              <v-text-field
                v-model="transferDialog.form.title"
                aria-label="资源标题"
                density="compact"
                variant="outlined"
                hide-details
              />
            </v-col>

            <v-col cols="12" sm="8">
              <div class="ph-transfer-label">分享链接</div>
              <v-text-field
                v-model="transferDialog.form.url"
                aria-label="分享链接"
                density="compact"
                variant="outlined"
                hide-details
              />
            </v-col>
            <v-col cols="12" sm="4">
              <div class="ph-transfer-label">提取码</div>
              <v-text-field
                v-model="transferDialog.form.password"
                aria-label="提取码"
                density="compact"
                variant="outlined"
                hide-details
              />
            </v-col>

            <v-col cols="12" sm="6">
              <div class="ph-transfer-label">目标网盘账号</div>
              <v-select
                v-model="transferDialog.form.account_id"
                :items="transferAccountItems"
                aria-label="目标网盘账号"
                placeholder="默认账号"
                density="compact"
                variant="outlined"
                clearable
                hide-details
                @update:model-value="onTransferAccountChange"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <div class="ph-transfer-label">媒体类型</div>
              <v-select
                v-model="transferDialog.form.media_type"
                :items="transferMediaTypeOptions"
                aria-label="媒体类型"
                density="compact"
                variant="outlined"
                hide-details
                @update:model-value="onTransferMediaTypeChange"
              />
            </v-col>

            <v-col cols="12">
              <div class="ph-transfer-label">目标保存目录</div>
              <div class="ph-transfer-dialog__directory">
                <v-text-field
                  v-model="transferDialog.form.target_path"
                  aria-label="目标保存目录"
                  placeholder="/影视/电影"
                  prepend-inner-icon="mdi-folder-outline"
                  density="compact"
                  variant="outlined"
                  hide-details
                  @update:model-value="transferDialog.form.target_cid = '0'"
                />
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-folder-open-outline"
                  class="ph-transfer-dialog__browse"
                  :disabled="!transferOptions.accounts.length"
                  @click="transferDirPickerOpen = true"
                >
                  浏览网盘目录
                </v-btn>
              </div>
            </v-col>

            <v-col cols="12" sm="6">
              <div class="ph-transfer-label">重复冲突策略</div>
              <v-select
                v-model="transferDialog.form.conflict_policy"
                :items="TRANSFER_CONFLICT_OPTIONS"
                aria-label="重复冲突策略"
                density="compact"
                variant="outlined"
                hide-details
              />
            </v-col>
            <v-col cols="12" sm="6">
              <div class="ph-transfer-label">按片名建子目录</div>
              <div class="ph-transfer-dialog__switch">
                <v-switch v-model="transferDialog.form.create_subdir" aria-label="按片名建子目录"
                  :label="transferDialog.form.create_subdir ? '已开启' : '未开启'"
                  color="primary" density="compact" hide-details inset />
              </div>
            </v-col>

            <v-col v-if="transferDialog.form.create_subdir" cols="12">
              <div class="ph-transfer-label">子目录名称</div>
              <v-text-field
                v-model="transferDialog.form.subdir_name"
                aria-label="子目录名称"
                placeholder="留空使用资源标题"
                density="compact"
                variant="outlined"
                hide-details
              />
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="ph-transfer-dialog__footer justify-end ga-2">
          <v-btn variant="text" size="small" @click="transferDialog.open = false">关闭</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            prepend-icon="mdi-check"
            :loading="transferDialog.submitting"
            :disabled="isInvalid(transferDialog.form) || !transferDialog.form.url?.trim() || !transferOptions.accounts.length"
            @click="submitTransfer"
          >
            确认转存
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <DirectoryPickerDialog
      v-model="transferDirPickerOpen"
      :api="api"
      :plugin-id="pluginId"
      mode="cloud"
      :account-id="transferDialog.form.account_id || transferOptions.default_account_id || ''"
      :account-name="selectedTransferAccount?.name || ''"
      :provider="selectedTransferAccount?.provider || 'p115'"
      :initial-path="transferDialog.form.target_path || '/'"
      :initial-cid="transferDialog.form.target_cid || '0'"
      title="选择转存目标目录"
      @select="onTransferDirSelected"
    />

    <ConfirmDialog
      v-model="confirmDeleteHistory.open"
      title="确认删除转存记录"
      :message="`确定要删除转存记录「${confirmDeleteHistory.record?.title || confirmDeleteHistory.record?.share_code || '未命名转存'}」吗？`"
      warning-text="仅删除历史记录，不会影响网盘中已转存的文件。"
      confirm-text="确认删除"
      color="error"
      icon="mdi-delete-alert-outline"
      :loading="Boolean(deletingHistoryId)"
      @confirm="confirmDeleteHistoryItem"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, onScopeDispose, reactive, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../../api/http.js";
import {
  CLOUD_TYPE_OPTIONS,
  TRANSFER_CONFLICT_OPTIONS,
  formatBytes,
  formatTimestamp,
} from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import { copyToClipboard } from "../../utils/clipboard.js";
import DirectoryPickerDialog from "../dialogs/DirectoryPickerDialog.vue";
import ConfirmDialog from "../dialogs/ConfirmDialog.vue";
import LinkCheckBadge from "../LinkCheckBadge.vue";
import { useLinkChecks } from "../../composables/useLinkChecks.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  initialSearch: { type: Object, default: null },
});
defineEmits(["back"]);
const heading = ref(null);
function focusHeading() {
  heading.value?.focus({ preventScroll: true });
  heading.value?.closest(".ph-page")?.scrollIntoView({ block: "start" });
}
defineExpose({ focusHeading });

const { snackbar, success, info, warning, error: showError } = useSnackbar();

const searching = ref(false);
const clearingCache = ref(false);
const hasSearched = ref(false);
const optionsLoaded = ref(false);
const searchPage = ref(1);
const searchPageSize = 20;
const resultSort = ref("default");
const confirmDeleteHistory = reactive({
  open: false,
  record: null,
});

const mediaKinds = [
  { value: "", label: "全部类型", icon: "mdi-view-grid-outline" },
  { value: "movie", label: "电影", icon: "mdi-filmstrip" },
  { value: "tv", label: "剧集", icon: "mdi-television-classic" },
];
const sortOptions = [
  { value: "default", label: "综合" },
  { value: "size", label: "体积" },
  { value: "latest", label: "最新" },
];

const sourceOptions = ref([
  { id: "pansou", label: "PanSou", enabled: true, configured: true },
  { id: "tg_channel", label: "Telegram", enabled: true, configured: true },
]);
const cloudTypeOptions = ref(
  CLOUD_TYPE_OPTIONS.map((c) => ({ value: c.value, label: c.title })),
);

const transferMediaTypeOptions = [
  { title: "默认目录", value: "" },
  { title: "电影", value: "movie" },
  { title: "剧集", value: "tv" },
];

const historyStatusOptions = [
  { title: "成功", value: "success" },
  { title: "已跳过", value: "skipped" },
  { title: "失败", value: "failed" },
  { title: "执行中", value: "running" },
];

const searchForm = reactive({
  keyword: props.initialSearch?.keyword || "",
  source: "pansou",
  cloud_types: ["115"],
  media_type: props.initialSearch?.mediaType || "",
  refresh: false,
});

const searchResults = ref([]);
const invalidExpanded = ref(false);
const { check, cancel, statusFor, isInvalid } = useLinkChecks(getClient);
let queryController;
let hasRequestedSearch = false;
let disposed = false;
onScopeDispose(() => {
  disposed = true;
  queryController?.abort();
});
watch(searchForm, () => {
  invalidExpanded.value = false;
  // Keep resolved verdicts for the displayed rows, but stop callbacks for the edited query.
  cancel(true);
  queryController?.abort();
  queryController = undefined;
  searching.value = false;
}, { flush: "sync" });
watch(resultSort, () => { invalidExpanded.value = false; }, { flush: "sync" });
const searchMeta = reactive({
  total: 0,
  took_ms: 0,
  cached: false,
  errors: [],
});

const transferOptions = reactive({
  accounts: [],
  default_account_id: "",
  default_target_path: "/",
  movie_target_path: "",
  tv_target_path: "",
});

const historyDialogOpen = ref(false);
const historyLoading = ref(false);
const historyItems = ref([]);
const historyTotal = ref(0);
const historyLabel = computed(() => historyTotal.value ? `转存历史（${historyTotal.value} 条）` : "转存历史");
const historyPage = ref(1);
const historyPageSize = 20;
const retryingId = ref("");
const deletingHistoryId = ref("");
const historyFilters = reactive({
  keyword: "",
  status: null,
});

const previewDialog = reactive({
  open: false,
  loading: false,
  error: "",
  item: null,
  data: null,
});

const transferDirPickerOpen = ref(false);

const transferDialog = reactive({
  open: false,
  submitting: false,
  result: null,
  form: {
    url: "",
    share_code: "",
    password: "",
    title: "",
    resource_type: "115",
    account_id: "",
    media_type: "",
    target_path: "/",
    target_cid: "0",
    create_subdir: false,
    subdir_name: "",
    conflict_policy: "skip",
    source: "manual",
    source_channel: "",
    source_url: "",
  },
});

const sortedResults = computed(() => {
  const list = [...searchResults.value];
  if (resultSort.value === "size") {
    list.sort((a, b) => (Number(b.size_bytes) || 0) - (Number(a.size_bytes) || 0));
  } else if (resultSort.value === "latest") {
    list.sort((a, b) => {
      const ta = a.published_at ? new Date(a.published_at).getTime() || Number(a.published_at) || 0 : 0;
      const tb = b.published_at ? new Date(b.published_at).getTime() || Number(b.published_at) || 0 : 0;
      return tb - ta;
    });
  }
  return list;
});

const resultGroups = computed(() => {
  const active = [];
  const invalid = [];
  for (const item of sortedResults.value) {
    (isInvalid(item) ? invalid : active).push(item);
  }
  return [{ kind: "active", items: active }, { kind: "invalid", items: invalid }]
    .filter(({ items }) => items.length);
});

const searchTotalPages = computed(() =>
  Math.max(1, Math.ceil((searchMeta.total || 0) / searchPageSize)),
);
const historyTotalPages = computed(() =>
  Math.max(1, Math.ceil((historyTotal.value || 0) / historyPageSize)),
);

const transferAccountItems = computed(() =>
  (transferOptions.accounts || []).map((acc) => ({
    title: `${acc.name || acc.id} (${cloudTypeLabel(acc.provider)})`,
    value: acc.id,
  })),
);

const selectedTransferAccount = computed(() => {
  const id = transferDialog.form.account_id || transferOptions.default_account_id;
  return (
    (transferOptions.accounts || []).find((acc) => acc.id === id) ||
    transferOptions.accounts[0] ||
    null
  );
});

const hasAvailableSearchSource = computed(() =>
  sourceOptions.value.some((s) => s.enabled !== false && s.configured !== false),
);

function isP115Resource(item) {
  const key = String(item?.cloud_type || item?.resource_type || "").toLowerCase();
  if (key === "115" || key === "p115") return true;
  const url = String(item?.share_url || item?.url || "").toLowerCase();
  return url.includes("115.com") || url.includes("115cdn.com") || url.includes("anxia.com");
}

function onTransferAccountChange() {
  transferDialog.form.target_path = resolveDefaultPathByMediaType(transferDialog.form.media_type);
  transferDialog.form.target_cid = "0";
}

function onTransferDirSelected(sel) {
  if (!sel) return;
  transferDialog.form.target_path = sel.path || "/";
  transferDialog.form.target_cid = sel.cid || "0";
}

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function cloudTypeLabel(val) {
  const key = String(val || "").toLowerCase();
  if (key === "p115" || key === "115") return "115 网盘";
  const found = CLOUD_TYPE_OPTIONS.find((c) => c.value === key);
  return found ? found.title : val || "网盘";
}

function formatDateText(val) {
  if (!val) return "";
  if (typeof val === "number") return formatTimestamp(val);
  return String(val).replace("T", " ").slice(0, 16);
}

function selectSource(id) {
  if (searchForm.source === id) return;
  searchForm.source = id; // Abort the previous query/checks before clearing its rows.
  searchResults.value = [];
  searchPage.value = 1;
  hasSearched.value = false;
  Object.assign(searchMeta, { total: 0, took_ms: 0, cached: false, errors: [] });
  if (searchForm.keyword?.trim()) void handleSearch(1);
}

function transferStatusColor(status) {
  const map = {
    success: "success",
    skipped: "info",
    failed: "error",
    running: "warning",
    pending: "default",
  };
  return map[status] || "default";
}

function transferStatusIcon(status) {
  const map = {
    success: "mdi-check-circle-outline",
    skipped: "mdi-skip-next-circle-outline",
    failed: "mdi-alert-circle-outline",
    running: "mdi-progress-clock",
  };
  return map[status] || "mdi-cloud-outline";
}

function transferStatusLabel(status, duplicate) {
  if (status === "skipped" || duplicate) return "重复跳过";
  const map = {
    success: "转存成功",
    failed: "转存失败",
    running: "转存中",
    pending: "等待中",
  };
  return map[status] || status || "未知";
}

async function copyText(text, label = "内容") {
  if (!text) return;
  const ok = await copyToClipboard(String(text));
  if (ok) success(`已复制${label}`);
  else showError("复制失败，请手动复制");
}

async function loadOptions() {
  const client = getClient();
  const [searchOptRes, transferOptRes] = await Promise.allSettled([
    client.get("search/options"),
    client.get("transfer/options"),
  ]);

  if (searchOptRes.status === "fulfilled" && searchOptRes.value) {
    // Late-arriving defaults must not edit the filters of a query already submitted.
    const data = searchOptRes.value;
    if (Array.isArray(data.sources) && data.sources.length) {
      sourceOptions.value = sourceOptions.value.map((option) =>
        data.sources.find((source) => source.id === option.id) || option,
      );
    }
    if (Array.isArray(data.cloud_types) && data.cloud_types.length) {
      cloudTypeOptions.value = data.cloud_types;
    }
    if (!hasRequestedSearch && Array.isArray(data.default_cloud_types) && data.default_cloud_types.length) {
      searchForm.cloud_types = [...data.default_cloud_types];
    }
  }

  if (transferOptRes.status === "fulfilled" && transferOptRes.value) {
    const data = transferOptRes.value;
    transferOptions.accounts = Array.isArray(data.accounts) ? data.accounts : [];
    transferOptions.default_account_id = data.default_account_id || "";
    transferOptions.default_target_path = data.default_target_path || "/";
    transferOptions.movie_target_path = data.movie_target_path || "";
    transferOptions.tv_target_path = data.tv_target_path || "";
  }
  optionsLoaded.value = true;
}

async function handleSearch(page = 1) {
  if (disposed || (props.initialSearch && !optionsLoaded.value)) return;
  const kw = String(searchForm.keyword || "").trim();
  if (!kw) {
    warning("请输入搜索关键词");
    return;
  }
  queryController?.abort();
  const controller = new AbortController();
  queryController = controller;
  hasRequestedSearch = true;
  invalidExpanded.value = false;
  cancel(true);
  const targetPage = typeof page === "number" ? page : 1;
  searching.value = true;
  try {
    const payload = {
      keyword: kw,
      sources: [searchForm.source],
      cloud_types: [...searchForm.cloud_types],
      refresh: searchForm.refresh,
      page: targetPage,
      page_size: searchPageSize,
    };
    if (searchForm.media_type) payload.media_type = searchForm.media_type;

    const data = await getClient().post("search/query", payload, { signal: controller.signal });
    if (controller.signal.aborted) return;
    hasSearched.value = true;
    searchPage.value = targetPage;
    searchResults.value = Array.isArray(data.items) ? data.items : [];
    searchMeta.total = data.total ?? searchResults.value.length;
    searchMeta.took_ms = data.took_ms ?? 0;
    searchMeta.cached = Boolean(data.cached);
    searchMeta.errors = Array.isArray(data.errors) ? data.errors : [];
    void check(searchResults.value);
  } catch (err) {
    if (controller.signal.aborted) return;
    hasSearched.value = true;
    searchResults.value = [];
    searchMeta.total = 0;
    showError(extractErrorMessage(err, "搜索失败"));
  } finally {
    if (queryController === controller) {
      queryController = undefined;
      searching.value = false;
    }
  }
}

async function handleClearCache() {
  clearingCache.value = true;
  try {
    await getClient().post("search/cache/clear", {});
    success("搜索缓存已清空");
  } catch (err) {
    showError(extractErrorMessage(err, "清空缓存失败"));
  } finally {
    clearingCache.value = false;
  }
}

async function openPreviewDialog(item) {
  if (isInvalid(item)) return;
  previewDialog.item = item;
  previewDialog.data = null;
  previewDialog.error = "";
  previewDialog.loading = true;
  previewDialog.open = true;
  try {
    const data = await getClient().post("transfer/preview", {
      url: item.share_url || item.url,
      password: item.password || "",
      account_id: transferOptions.default_account_id || undefined,
    });
    previewDialog.data = data;
  } catch (err) {
    previewDialog.error = extractErrorMessage(err, "解析分享内容失败");
  } finally {
    previewDialog.loading = false;
  }
}

function resolveDefaultPathByMediaType(mediaType) {
  if (mediaType === "movie" && transferOptions.movie_target_path) {
    return transferOptions.movie_target_path;
  }
  if (mediaType === "tv" && transferOptions.tv_target_path) {
    return transferOptions.tv_target_path;
  }
  return transferOptions.default_target_path || "/";
}

function openTransferDialog(item) {
  if (isInvalid(item)) return;
  const mType =
    item.media_type === "movie" || item.media_type === "tv"
      ? item.media_type
      : searchForm.media_type || "";
  transferDialog.result = null;
  transferDialog.form = {
    url: item.share_url || item.url || "",
    share_code: item.share_code || "",
    password: item.password || "",
    title: item.title || "",
    resource_type: item.resource_type || item.cloud_type || "115",
    account_id: transferOptions.default_account_id || transferOptions.accounts[0]?.id || "",
    media_type: mType,
    target_path: resolveDefaultPathByMediaType(mType),
    target_cid: "0",
    create_subdir: false,
    subdir_name: "",
    conflict_policy: "skip",
    source: item.source || "manual",
    source_channel: item.channel || "",
    source_url: item.message_url || "",
  };
  transferDialog.open = true;
}

function switchPreviewToTransfer() {
  const item = previewDialog.item;
  previewDialog.open = false;
  if (item) openTransferDialog(item);
}

function onTransferMediaTypeChange(val) {
  transferDialog.form.target_path = resolveDefaultPathByMediaType(val);
  transferDialog.form.target_cid = "0";
}

async function submitTransfer() {
  if (isInvalid(transferDialog.form)) return;
  transferDialog.submitting = true;
  transferDialog.result = null;
  try {
    const payload = {
      url: transferDialog.form.url.trim(),
      share_code: transferDialog.form.share_code || undefined,
      password: transferDialog.form.password || "",
      title: transferDialog.form.title || "",
      resource_type: transferDialog.form.resource_type || "115",
      account_id: transferDialog.form.account_id || undefined,
      media_type: transferDialog.form.media_type || undefined,
      target_path: transferDialog.form.target_path || "/",
      create_subdir: Boolean(transferDialog.form.create_subdir),
      subdir_name: transferDialog.form.create_subdir
        ? transferDialog.form.subdir_name?.trim() || undefined
        : undefined,
      conflict_policy: transferDialog.form.conflict_policy || "skip",
      source: transferDialog.form.source || "manual",
      source_channel: transferDialog.form.source_channel || undefined,
      source_url: transferDialog.form.source_url || undefined,
    };
    const res = await getClient().post("transfer/execute", payload);
    if (res.duplicate || res.skipped) {
      transferDialog.result = {
        type: "info",
        message: "该资源此前已成功转存至相同目录，已自动去重跳过。",
      };
      info("资源已存在，自动去重跳过");
    } else {
      const count = res.record?.file_count ?? 0;
      transferDialog.result = {
        type: "success",
        message: `转存成功！已保存 ${count} 个文件至 ${res.record?.target_path || payload.target_path}。`,
      };
      success("资源转存成功");
    }
    fetchHistory(1);
  } catch (err) {
    const msg = extractErrorMessage(err, "转存失败");
    transferDialog.result = { type: "error", message: msg };
    showError(msg);
  } finally {
    transferDialog.submitting = false;
  }
}

function openHistoryDialog() {
  historyDialogOpen.value = true;
  fetchHistory(1);
}

async function fetchHistory(page = historyPage.value) {
  historyPage.value = typeof page === "number" ? page : 1;
  historyLoading.value = true;
  try {
    const params = {
      page: historyPage.value,
      page_size: historyPageSize,
    };
    if (historyFilters.status) params.status = historyFilters.status;
    if (historyFilters.keyword?.trim()) params.keyword = historyFilters.keyword.trim();
    const data = await getClient().get("transfer/history", params);
    historyItems.value = Array.isArray(data.items) ? data.items : [];
    historyTotal.value = data.total ?? historyItems.value.length;
  } catch (err) {
    showError(extractErrorMessage(err, "获取转存历史失败"));
  } finally {
    historyLoading.value = false;
  }
}

async function handleRetryTransfer(rec) {
  retryingId.value = rec.id;
  try {
    await getClient().post(`transfer/history/${rec.id}/retry`, {});
    success("已重新执行转存");
    await fetchHistory();
  } catch (err) {
    showError(extractErrorMessage(err, "重试转存失败"));
  } finally {
    retryingId.value = "";
  }
}

function requestDeleteHistory(rec) {
  confirmDeleteHistory.record = rec;
  confirmDeleteHistory.open = true;
}

async function confirmDeleteHistoryItem() {
  const rec = confirmDeleteHistory.record;
  if (!rec) return;
  deletingHistoryId.value = rec.id;
  try {
    await getClient().del(`transfer/history/${rec.id}`);
    confirmDeleteHistory.open = false;
    confirmDeleteHistory.record = null;
    success("已删除转存记录");
    await fetchHistory();
  } catch (err) {
    showError(extractErrorMessage(err, "删除记录失败"));
  } finally {
    deletingHistoryId.value = "";
  }
}

onMounted(async () => {
  fetchHistory(1);
  await loadOptions();
  if (props.initialSearch?.keyword) handleSearch(1);
});
</script>

<style scoped>
.ph-search-form { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; }
.ph-search-form__input { flex: 1 1 220px; min-width: 0; }
.ph-search-form__actions { display: flex; align-items: center; gap: 10px; margin-inline-start: auto; }
.ph-media-toggle.v-btn-toggle {
  display: inline-flex;
  height: auto;
  gap: 4px;
  padding: 3px;
  border-radius: 12px;
  background-color: rgba(var(--v-theme-on-surface), .06);
}
.ph-media-toggle .ph-media-toggle__button.v-btn {
  width: 36px;
  min-width: 36px;
  border-radius: 9px;
}
.ph-media-toggle .ph-media-toggle__button[aria-pressed="true"] {
  background-color: rgba(var(--v-theme-primary), .14);
}
.ph-search-form__actions .ph-search-form__submit.v-btn { width: 36px; height: 36px; }
.ph-compact-filters > div, .ph-compact-filters > div > div { flex-wrap: wrap; min-width: 0; }
.ph-compact-filters {
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.ph-transfer-dialog {
  --ph-transfer-height: 44px;
  --ph-transfer-gutter: 24px;
}
.ph-transfer-dialog .ph-transfer-dialog__header,
.ph-transfer-dialog .ph-transfer-dialog__footer { padding: 12px var(--ph-transfer-gutter); }
.ph-transfer-dialog .ph-transfer-dialog__body { padding: 18px var(--ph-transfer-gutter) 22px; }
.ph-transfer-dialog__grid { row-gap: 8px; }
.ph-transfer-dialog__grid > [class*="v-col"] { padding-inline: 7px; }
.ph-transfer-label {
  margin-bottom: 6px;
  color: rgba(var(--v-theme-on-surface), .76);
  font-size: 13px;
  font-weight: 600;
}
.ph-transfer-dialog__directory { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; }
.ph-transfer-dialog :deep(.v-field__input),
.ph-transfer-dialog__switch { min-height: var(--ph-transfer-height); }
.ph-transfer-dialog__browse.v-btn { height: var(--ph-transfer-height); border-radius: 9px; }
.ph-transfer-dialog__switch {
  display: flex;
  align-items: center;
  padding: 0 10px 0 12px;
  border: 1px solid rgba(var(--v-border-color), .24);
  border-radius: 9px;
  background-color: rgba(var(--v-theme-on-surface), .025);
}
.ph-transfer-dialog__switch :deep(.v-selection-control) { justify-content: space-between; }
.ph-transfer-dialog__switch :deep(.v-selection-control__wrapper) { order: 1; }
@media (max-width: 599px) {
  .ph-transfer-dialog { --ph-transfer-gutter: 16px; }
  .ph-transfer-dialog__directory { gap: 8px; }
  .ph-transfer-dialog__browse.v-btn { padding-inline: 9px; }
}

.ph-result-title {
  line-height: 1.4;
  word-break: break-word;
}

.cursor-pointer {
  cursor: pointer;
}
</style>

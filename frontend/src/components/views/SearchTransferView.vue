<template>
  <div class="panhub-search-transfer">
    <!-- 顶部子导航：资源搜索 / 转存历史 -->
    <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-4">
      <v-btn-toggle
        v-model="subTab"
        mandatory
        color="primary"
        variant="outlined"
        density="comfortable"
        rounded="lg"
      >
        <v-btn value="search" prepend-icon="mdi-cloud-search-outline">
          资源搜索
        </v-btn>
        <v-btn value="history" prepend-icon="mdi-history">
          转存历史
          <v-chip
            v-if="historyTotal > 0"
            size="x-small"
            variant="tonal"
            color="primary"
            class="ml-2"
          >
            {{ historyTotal }}
          </v-chip>
        </v-btn>
      </v-btn-toggle>

      <div class="d-flex align-center ga-2">
        <v-btn
          v-if="subTab === 'search'"
          size="small"
          variant="tonal"
          color="warning"
          prepend-icon="mdi-broom"
          :loading="clearingCache"
          @click="handleClearCache"
        >
          清空搜索缓存
        </v-btn>
        <v-btn
          v-else
          size="small"
          variant="tonal"
          prepend-icon="mdi-refresh"
          :loading="historyLoading"
          @click="fetchHistory"
        >
          刷新历史
        </v-btn>
      </div>
    </div>

    <!-- ==================== 子视图 1：资源搜索 ==================== -->
    <div v-if="subTab === 'search'">
      <!-- 搜索控制卡片 -->
      <v-card variant="outlined" rounded="lg" class="mb-4">
        <v-card-text class="pa-4">
          <v-row dense align="center">
            <v-col cols="12" md="7">
              <v-text-field
                v-model="searchForm.keyword"
                label="搜索关键词（仅输入纯片名或关键词，切勿拼接年份）"
                placeholder="例如：流浪地球、沙丘、三体"
                prepend-inner-icon="mdi-magnify"
                variant="outlined"
                density="comfortable"
                clearable
                hide-details="auto"
                @keyup.enter="handleSearch(1)"
              />
            </v-col>
            <v-col cols="6" sm="4" md="2">
              <v-select
                v-model="searchForm.media_type"
                :items="searchMediaTypeOptions"
                label="媒体类型"
                variant="outlined"
                density="comfortable"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="4" md="3" class="d-flex align-center ga-2">
              <v-btn
                color="primary"
                variant="flat"
                size="large"
                block
                prepend-icon="mdi-magnify"
                :loading="searching"
                @click="handleSearch(1)"
              >
                搜索资源
              </v-btn>
            </v-col>
          </v-row>

          <!-- 来源、网盘类型与高级后置过滤 -->
          <v-row dense class="mt-3" align="center">
            <v-col cols="12" md="5">
              <div class="text-caption text-medium-emphasis mb-1">搜索源</div>
              <div class="d-flex flex-wrap ga-2">
                <v-chip
                  v-for="src in sourceOptions"
                  :key="src.id"
                  :color="searchForm.sources.includes(src.id) ? 'primary' : 'default'"
                  :variant="searchForm.sources.includes(src.id) ? 'flat' : 'outlined'"
                  size="small"
                  filter
                  @click="toggleSource(src.id)"
                >
                  {{ src.label || src.id }}
                  <span v-if="src.configured === false" class="ml-1 text-caption opacity-70">
                    (未配置)
                  </span>
                </v-chip>
              </div>
            </v-col>

            <v-col cols="12" md="4">
              <v-select
                v-model="searchForm.cloud_types"
                :items="cloudTypeOptions"
                item-title="label"
                item-value="value"
                label="网盘类型筛选"
                multiple
                chips
                closable-chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" md="3" class="d-flex align-center justify-md-end ga-3">
              <v-switch
                v-model="searchForm.refresh"
                label="跳过缓存"
                color="primary"
                density="compact"
                hide-details
              />
              <v-btn
                variant="text"
                size="small"
                :prepend-icon="showAdvancedFilter ? 'mdi-chevron-up' : 'mdi-tune'"
                @click="showAdvancedFilter = !showAdvancedFilter"
              >
                后置过滤
              </v-btn>
            </v-col>
          </v-row>

          <v-expand-transition>
            <div v-if="showAdvancedFilter" class="mt-3 pt-3 border-t">
              <v-row dense align="center">
                <v-col cols="6" sm="3">
                  <v-text-field
                    v-model.number="searchForm.year"
                    label="年份过滤（仅后置匹配）"
                    placeholder="如 2023"
                    type="number"
                    min="1900"
                    max="2100"
                    density="compact"
                    variant="outlined"
                    clearable
                    hide-details="auto"
                  />
                </v-col>
                <v-col cols="6" sm="3">
                  <v-text-field
                    v-model.number="searchForm.season"
                    label="季数过滤（仅后置匹配）"
                    placeholder="如 1"
                    type="number"
                    min="1"
                    max="99"
                    density="compact"
                    variant="outlined"
                    clearable
                    hide-details="auto"
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <div class="text-caption text-medium-emphasis">
                    提示：年份与季数仅用于搜索结果的后置精准匹配，绝不会拼接到 PanSou 或 TG 关键词中。
                  </div>
                </v-col>
              </v-row>
            </div>
          </v-expand-transition>
        </v-card-text>
      </v-card>

      <!-- 源级诊断条 -->
      <v-card
        v-if="hasSearched"
        variant="tonal"
        color="surface-variant"
        rounded="lg"
        class="mb-4 px-4 py-2"
      >
        <div class="d-flex flex-wrap align-center justify-space-between ga-2 text-caption">
          <div class="d-flex flex-wrap align-center ga-3">
            <span>
              共命中 <strong>{{ searchMeta.total }}</strong> 条结果
            </span>
            <span>
              耗时 <strong>{{ searchMeta.took_ms ?? 0 }} ms</strong>
            </span>
            <v-chip
              size="x-small"
              :color="searchMeta.cached ? 'info' : 'success'"
              variant="tonal"
            >
              {{ searchMeta.cached ? "命中缓存" : "实时检索" }}
            </v-chip>
          </div>

          <div v-if="sourceDiagnostics.length" class="d-flex flex-wrap align-center ga-2">
            <v-chip
              v-for="diag in sourceDiagnostics"
              :key="diag.source"
              size="x-small"
              :color="diag.error ? 'error' : 'primary'"
              variant="outlined"
            >
              {{ diag.label || diag.source }}:
              <template v-if="diag.error">{{ diag.error }}</template>
              <template v-else>
                {{ diag.hit_count ?? 0 }} 条 · {{ diag.took_ms ?? 0 }}ms
              </template>
            </v-chip>
          </div>
        </div>

        <v-alert
          v-if="searchMeta.errors?.length"
          type="warning"
          variant="tonal"
          density="compact"
          class="mt-2 text-caption"
        >
          <div v-for="(errItem, idx) in searchMeta.errors" :key="idx">
            <strong>{{ errItem.source || "搜索源" }}：</strong>
            {{ errItem.message || errItem.error || String(errItem) }}
          </div>
        </v-alert>
      </v-card>

      <!-- 搜索结果列表 -->
      <div v-if="searching" class="py-10 text-center">
        <v-progress-circular indeterminate color="primary" size="42" />
        <div class="text-body-2 text-medium-emphasis mt-3">正在聚合检索各网盘搜索源...</div>
      </div>

      <v-card
        v-else-if="!hasSearched"
        variant="outlined"
        rounded="lg"
        class="pa-8 text-center"
      >
        <v-avatar color="primary" variant="tonal" size="56" class="mb-3">
          <v-icon icon="mdi-cloud-search-outline" size="30" />
        </v-avatar>
        <div class="text-subtitle-1 font-weight-bold mb-1">跨源网盘资源聚合搜索</div>
        <div class="text-body-2 text-medium-emphasis mx-auto" style="max-width: 520px;">
          输入片名或关键词即可同时检索 PanSou 与 Telegram 公开频道，支持提取码自动解析、分享目录预览与一键转存到指定网盘账号。
        </div>
      </v-card>

      <v-card
        v-else-if="!searchResults.length"
        variant="outlined"
        rounded="lg"
        class="pa-8 text-center"
      >
        <v-icon icon="mdi-file-search-outline" size="44" color="medium-emphasis" class="mb-2" />
        <div class="text-subtitle-1 font-weight-bold">未找到匹配资源</div>
        <div class="text-caption text-medium-emphasis mt-1">
          请尝试简化关键词、放宽网盘类型筛选，或勾选「跳过缓存」重新检索。
        </div>
      </v-card>

      <div v-else>
        <v-row dense>
          <v-col
            v-for="item in searchResults"
            :key="item.id || item.share_url || item.url"
            cols="12"
            md="6"
          >
            <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column">
              <v-card-text class="pa-3 flex-grow-1">
                <!-- 头部徽章 -->
                <div class="d-flex flex-wrap align-center justify-space-between ga-1 mb-2">
                  <div class="d-flex flex-wrap align-center ga-1">
                    <v-chip size="x-small" color="primary" variant="tonal">
                      {{ item.source_label || item.source || "未知源" }}
                    </v-chip>
                    <v-chip size="x-small" color="info" variant="flat">
                      {{ cloudTypeLabel(item.cloud_type || item.resource_type) }}
                    </v-chip>
                    <v-chip
                      v-if="item.channel_name || item.channel"
                      size="x-small"
                      variant="outlined"
                    >
                      {{ item.channel_name || item.channel }}
                    </v-chip>
                  </div>
                  <span v-if="item.published_at" class="text-caption text-medium-emphasis">
                    {{ formatDateText(item.published_at) }}
                  </span>
                </div>

                <!-- 标题 -->
                <div class="text-subtitle-2 font-weight-bold mb-2 result-title">
                  {{ item.title || "未命名资源" }}
                </div>

                <!-- 解析标签与元信息 -->
                <div class="d-flex flex-wrap align-center ga-1 mb-2">
                  <v-chip
                    v-if="item.size_text || item.size_bytes"
                    size="x-small"
                    color="secondary"
                    variant="tonal"
                    prepend-icon="mdi-harddisk"
                  >
                    {{ item.size_text || formatBytes(item.size_bytes) }}
                  </v-chip>
                  <v-chip v-if="item.year" size="x-small" variant="tonal">
                    {{ item.year }}
                  </v-chip>
                  <v-chip v-if="item.season" size="x-small" variant="tonal">
                    S{{ String(item.season).padStart(2, "0") }}
                  </v-chip>
                  <v-chip
                    v-for="tag in (item.tags || []).slice(0, 6)"
                    :key="tag"
                    size="x-small"
                    color="teal"
                    variant="tonal"
                  >
                    {{ tag }}
                  </v-chip>
                </div>

                <!-- 链接与提取码 -->
                <div class="d-flex flex-wrap align-center ga-2 text-caption text-medium-emphasis">
                  <span class="text-truncate" style="max-width: 260px;">
                    {{ item.share_url || item.url }}
                  </span>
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
                </div>
              </v-card-text>

              <v-divider />

              <v-card-actions class="px-3 py-2 flex-wrap ga-1">
                <v-btn
                  size="x-small"
                  variant="text"
                  prepend-icon="mdi-content-copy"
                  @click="copyText(item.share_url || item.url, '分享链接')"
                >
                  复制链接
                </v-btn>
                <v-btn
                  size="x-small"
                  variant="tonal"
                  color="info"
                  prepend-icon="mdi-file-eye-outline"
                  @click="openPreviewDialog(item)"
                >
                  文件预览
                </v-btn>
                <v-spacer />
                <v-btn
                  size="x-small"
                  variant="flat"
                  color="primary"
                  prepend-icon="mdi-cloud-download-outline"
                  @click="openTransferDialog(item)"
                >
                  一键转存
                </v-btn>
              </v-card-actions>
            </v-card>
          </v-col>
        </v-row>

        <!-- 分页 -->
        <div v-if="searchTotalPages > 1" class="d-flex justify-center mt-4">
          <v-pagination
            v-model="searchPage"
            :length="searchTotalPages"
            :total-visible="7"
            density="comfortable"
            @update:model-value="handleSearch"
          />
        </div>
      </div>
    </div>

    <!-- ==================== 子视图 2：转存历史 ==================== -->
    <div v-else>
      <v-card variant="outlined" rounded="lg" class="mb-4">
        <v-card-text class="pa-3">
          <v-row dense align="center">
            <v-col cols="12" sm="5">
              <v-text-field
                v-model="historyFilters.keyword"
                label="检索标题 / 路径 / 分享码"
                prepend-inner-icon="mdi-magnify"
                density="compact"
                variant="outlined"
                clearable
                hide-details
                @keyup.enter="fetchHistory(1)"
              />
            </v-col>
            <v-col cols="8" sm="4">
              <v-select
                v-model="historyFilters.status"
                :items="historyStatusOptions"
                label="转存状态"
                density="compact"
                variant="outlined"
                clearable
                hide-details
                @update:model-value="fetchHistory(1)"
              />
            </v-col>
            <v-col cols="4" sm="3">
              <v-btn
                color="primary"
                variant="tonal"
                block
                prepend-icon="mdi-magnify"
                :loading="historyLoading"
                @click="fetchHistory(1)"
              >
                筛选
              </v-btn>
            </v-col>
          </v-row>
        </v-card-text>
      </v-card>

      <v-card variant="outlined" rounded="lg">
        <v-progress-linear v-if="historyLoading" indeterminate color="primary" />
        <div v-if="!historyItems.length && !historyLoading" class="pa-8 text-center">
          <v-icon icon="mdi-history" size="42" color="medium-emphasis" class="mb-2" />
          <div class="text-subtitle-2 font-weight-bold">暂无转存记录</div>
          <div class="text-caption text-medium-emphasis mt-1">
            在资源搜索中执行一键转存或通过订阅自动转存后，记录将显示在此处。
          </div>
        </div>

        <v-list v-else lines="three" class="py-0">
          <template v-for="(rec, idx) in historyItems" :key="rec.id">
            <v-list-item class="py-3">
              <template #prepend>
                <v-avatar :color="transferStatusColor(rec.status)" variant="tonal" size="38">
                  <v-icon :icon="transferStatusIcon(rec.status)" size="20" />
                </v-avatar>
              </template>

              <v-list-item-title class="text-subtitle-2 font-weight-bold d-flex flex-wrap align-center ga-2">
                <span>{{ rec.title || rec.share_code || "未命名转存" }}</span>
                <v-chip size="x-small" :color="transferStatusColor(rec.status)" variant="tonal">
                  {{ transferStatusLabel(rec.status, rec.duplicate) }}
                </v-chip>
                <v-chip size="x-small" variant="outlined">
                  {{ cloudTypeLabel(rec.resource_type || rec.provider) }}
                </v-chip>
                <v-chip v-if="rec.source" size="x-small" variant="tonal" color="secondary">
                  {{ rec.source === "manual" ? "手动转存" : rec.source }}
                </v-chip>
              </v-list-item-title>

              <v-list-item-subtitle class="mt-1">
                <div class="d-flex flex-wrap ga-3 text-caption">
                  <span>目标路径：<strong>{{ rec.target_path || "/" }}</strong></span>
                  <span v-if="rec.file_count">文件数：{{ rec.file_count }}</span>
                  <span v-if="rec.total_size">总大小：{{ formatBytes(rec.total_size) }}</span>
                  <span>时间：{{ formatTimestamp(rec.created_at) }}</span>
                </div>
                <div v-if="rec.error_message" class="text-caption text-error mt-1">
                  错误：{{ rec.error_message }}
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
                    @click="handleDeleteHistory(rec)"
                  />
                </div>
              </template>
            </v-list-item>
            <v-divider v-if="idx < historyItems.length - 1" />
          </template>
        </v-list>

        <div v-if="historyTotalPages > 1" class="d-flex justify-center py-3">
          <v-pagination
            v-model="historyPage"
            :length="historyTotalPages"
            :total-visible="7"
            density="compact"
            @update:model-value="fetchHistory"
          />
        </div>
      </v-card>
    </div>

    <!-- ==================== 弹窗：分享文件预览 ==================== -->
    <v-dialog v-model="previewDialog.open" max-width="640">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between">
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
            @click="switchPreviewToTransfer"
          >
            立即转存
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：一键转存 ==================== -->
    <v-dialog v-model="transferDialog.open" max-width="560">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center ga-2">
          <v-icon icon="mdi-cloud-download-outline" color="primary" />
          <span>一键转存到网盘</span>
        </v-card-title>
        <v-divider />
        <v-card-text class="pt-4">
          <v-alert
            v-if="transferDialog.result"
            :type="transferDialog.result.type"
            variant="tonal"
            density="comfortable"
            class="mb-4"
          >
            {{ transferDialog.result.message }}
          </v-alert>

          <v-row dense>
            <v-col cols="12">
              <v-text-field
                v-model="transferDialog.form.title"
                label="资源标题"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="8">
              <v-text-field
                v-model="transferDialog.form.url"
                label="分享链接"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="4">
              <v-text-field
                v-model="transferDialog.form.password"
                label="提取码"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="6">
              <v-select
                v-model="transferDialog.form.account_id"
                :items="transferAccountItems"
                label="目标网盘账号"
                placeholder="留空使用默认账号"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-select
                v-model="transferDialog.form.media_type"
                :items="transferMediaTypeOptions"
                label="媒体类型（联动默认目录）"
                density="compact"
                variant="outlined"
                hide-details="auto"
                @update:model-value="onTransferMediaTypeChange"
              />
            </v-col>

            <v-col cols="12">
              <v-text-field
                v-model="transferDialog.form.target_path"
                label="目标保存目录"
                placeholder="/影视/电影"
                prepend-inner-icon="mdi-folder-outline"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="6">
              <v-select
                v-model="transferDialog.form.conflict_policy"
                :items="TRANSFER_CONFLICT_OPTIONS"
                label="重复冲突策略"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6" class="d-flex align-center">
              <v-switch
                v-model="transferDialog.form.create_subdir"
                label="按片名创建子目录"
                color="primary"
                density="compact"
                hide-details
              />
            </v-col>

            <v-col v-if="transferDialog.form.create_subdir" cols="12">
              <v-text-field
                v-model="transferDialog.form.subdir_name"
                label="子目录名称（留空默认使用资源标题）"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="transferDialog.open = false">关闭</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            prepend-icon="mdi-check"
            :loading="transferDialog.submitting"
            :disabled="!transferDialog.form.url?.trim()"
            @click="submitTransfer"
          >
            确认转存
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../../api/http.js";
import {
  CLOUD_TYPE_OPTIONS,
  TRANSFER_CONFLICT_OPTIONS,
  formatBytes,
  formatTimestamp,
} from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  initialSubTab: { type: String, default: "search" },
});

const { snackbar, success, info, warning, error: showError } = useSnackbar();

const subTab = ref(props.initialSubTab === "history" ? "history" : "search");
const showAdvancedFilter = ref(false);
const searching = ref(false);
const clearingCache = ref(false);
const hasSearched = ref(false);
const searchPage = ref(1);
const searchPageSize = 20;

const sourceOptions = ref([
  { id: "pansou", label: "PanSou", enabled: true, configured: true },
  { id: "tg_channel", label: "Telegram 频道", enabled: true, configured: true },
]);
const cloudTypeOptions = ref(
  CLOUD_TYPE_OPTIONS.map((c) => ({ value: c.value, label: c.title })),
);

const searchMediaTypeOptions = [
  { title: "全部类型", value: "" },
  { title: "电影", value: "movie" },
  { title: "剧集", value: "tv" },
];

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
  keyword: "",
  sources: ["pansou", "tg_channel"],
  cloud_types: ["115"],
  media_type: "",
  year: null,
  season: null,
  refresh: false,
});

const searchResults = ref([]);
const searchMeta = reactive({
  total: 0,
  took_ms: 0,
  cached: false,
  errors: [],
  source_stats: [],
});

const transferOptions = reactive({
  accounts: [],
  default_account_id: "",
  default_target_path: "/",
  movie_target_path: "",
  tv_target_path: "",
});

const historyLoading = ref(false);
const historyItems = ref([]);
const historyTotal = ref(0);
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
    create_subdir: false,
    subdir_name: "",
    conflict_policy: "skip",
    source: "manual",
    source_channel: "",
    source_url: "",
  },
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

const sourceDiagnostics = computed(() => {
  if (Array.isArray(searchMeta.source_stats) && searchMeta.source_stats.length) {
    return searchMeta.source_stats;
  }
  if (searchMeta.source_stats && typeof searchMeta.source_stats === "object") {
    return Object.entries(searchMeta.source_stats).map(([source, val]) => ({
      source,
      ...(typeof val === "object" ? val : {}),
    }));
  }
  return [];
});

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

function toggleSource(id) {
  const idx = searchForm.sources.indexOf(id);
  if (idx >= 0) {
    if (searchForm.sources.length > 1) {
      searchForm.sources.splice(idx, 1);
    }
  } else {
    searchForm.sources.push(id);
  }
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
  try {
    await navigator.clipboard.writeText(String(text));
    success(`已复制${label}`);
  } catch {
    showError("复制失败，请手动复制");
  }
}

async function loadOptions() {
  const client = getClient();
  const [searchOptRes, transferOptRes] = await Promise.allSettled([
    client.get("search/options"),
    client.get("transfer/options"),
  ]);

  if (searchOptRes.status === "fulfilled" && searchOptRes.value) {
    const data = searchOptRes.value;
    if (Array.isArray(data.sources) && data.sources.length) {
      sourceOptions.value = data.sources;
      const enabledIds = data.sources.filter((s) => s.enabled !== false).map((s) => s.id);
      if (enabledIds.length) {
        searchForm.sources = enabledIds;
      }
    }
    if (Array.isArray(data.cloud_types) && data.cloud_types.length) {
      cloudTypeOptions.value = data.cloud_types;
    }
    if (Array.isArray(data.default_cloud_types) && data.default_cloud_types.length) {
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
}

async function handleSearch(page = 1) {
  const kw = String(searchForm.keyword || "").trim();
  if (!kw) {
    warning("请输入搜索关键词");
    return;
  }
  searchPage.value = typeof page === "number" ? page : 1;
  searching.value = true;
  hasSearched.value = true;
  try {
    const payload = {
      keyword: kw,
      sources: searchForm.sources,
      cloud_types: searchForm.cloud_types,
      refresh: searchForm.refresh,
      page: searchPage.value,
      page_size: searchPageSize,
    };
    if (searchForm.media_type) payload.media_type = searchForm.media_type;
    if (searchForm.year) payload.year = Number(searchForm.year);
    if (searchForm.season) payload.season = Number(searchForm.season);

    const data = await getClient().post("search/query", payload);
    searchResults.value = Array.isArray(data.items) ? data.items : [];
    searchMeta.total = data.total ?? searchResults.value.length;
    searchMeta.took_ms = data.took_ms ?? 0;
    searchMeta.cached = Boolean(data.cached);
    searchMeta.errors = Array.isArray(data.errors) ? data.errors : [];
    searchMeta.source_stats = data.source_stats || data.diagnostics || [];
  } catch (err) {
    searchResults.value = [];
    searchMeta.total = 0;
    showError(extractErrorMessage(err, "搜索失败"));
  } finally {
    searching.value = false;
  }
}

async function handleClearCache() {
  clearingCache.value = true;
  try {
    await getClient().post("search/cache/clear", {});
    success("搜索结果缓存已清空");
  } catch (err) {
    showError(extractErrorMessage(err, "清空缓存失败"));
  } finally {
    clearingCache.value = false;
  }
}

async function openPreviewDialog(item) {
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
  const mType = item.media_type === "movie" || item.media_type === "tv" ? item.media_type : "";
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
}

async function submitTransfer() {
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

async function handleDeleteHistory(rec) {
  deletingHistoryId.value = rec.id;
  try {
    await getClient().del(`transfer/history/${rec.id}`);
    success("已删除转存记录");
    await fetchHistory();
  } catch (err) {
    showError(extractErrorMessage(err, "删除记录失败"));
  } finally {
    deletingHistoryId.value = "";
  }
}

watch(
  () => props.initialSubTab,
  (val) => {
    if (val === "search" || val === "history") {
      subTab.value = val;
    }
  },
);

watch(subTab, (val) => {
  if (val === "history") {
    fetchHistory(1);
  }
});

onMounted(() => {
  loadOptions();
  fetchHistory(1);
});
</script>

<style scoped>
.result-title {
  line-height: 1.4;
  word-break: break-word;
}
.cursor-pointer {
  cursor: pointer;
}
</style>

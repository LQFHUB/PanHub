// SPDX-License-Identifier: GPL-3.0-or-later

export const API_PREFIX = "plugin/PanHub";

/**
 * 拼接插件相对 API 路径（不自行附带认证 Token，由 MoviePilot 宿主 props.api 注入）
 */
export function buildPluginPath(path = "", pluginId = "PanHub") {
  const prefix = pluginId ? `plugin/${pluginId}` : API_PREFIX;
  const clean = String(path || "").replace(/^\/+/, "");
  return clean ? `${prefix}/${clean}` : prefix;
}

/**
 * 构造 PanHub 专用海报代理 URL（确保豆瓣/TMDB 海报稳定加载且防盗链不裂图）
 * 支持直接传入后端返回项或原始 URL；若后端已返回 poster_proxy_url 则优先使用。
 */
export function buildPosterProxyUrl(rawUrl, pluginId = "PanHub") {
  if (rawUrl && typeof rawUrl === "object") {
    const proxy = String(rawUrl.poster_proxy_url || "").trim();
    if (proxy) return proxy;
    return buildPosterProxyUrl(rawUrl.poster_url || rawUrl.poster || "", pluginId);
  }
  const raw = String(rawUrl || "").trim();
  if (!raw) return "";
  if (
    raw.startsWith("/api/v1/plugin/") ||
    raw.startsWith("/api/v1/system/img/") ||
    raw.startsWith("data:")
  ) {
    return raw;
  }
  if (/^https?:\/\//i.test(raw)) {
    const id = pluginId || "PanHub";
    return `/api/v1/plugin/${id}/poster-proxy?url=${encodeURIComponent(raw)}`;
  }
  return raw;
}

/**
 * 构造 MoviePilot 宿主同源图片代理 URL（保留旧方法兼容既有页面）
 */
export function proxyImageUrl(url, pluginId = "PanHub") {
  return buildPosterProxyUrl(url, pluginId);
}

/**
 * 统一解包 MoviePilot / PanHub 响应格式 { code, msg, data }
 */
export function unwrapResponse(raw) {
  const body = raw && typeof raw === "object" && "data" in raw && "status" in raw
    ? raw.data
    : raw;

  if (body == null) {
    return {};
  }

  if (typeof body === "object" && "code" in body) {
    if (Number(body.code) !== 0) {
      const err = new Error(body.msg || body.message || "请求失败");
      err.code = body.code;
      err.payload = body.data;
      throw err;
    }
    return body.data ?? {};
  }

  if (typeof body === "object" && body.success === false) {
    throw new Error(body.message || body.msg || "操作失败");
  }

  return body;
}

/**
 * 提取可读错误消息
 */
export function extractErrorMessage(err, fallback = "请求失败，请稍后重试") {
  if (!err) return fallback;
  if (typeof err === "string") return err;
  const respData = err?.response?.data;
  if (respData && typeof respData === "object") {
    return respData.msg || respData.message || respData.detail || err.message || fallback;
  }
  return err.message || fallback;
}

/**
 * 基于宿主注入的 props.api 创建 PanHub 客户端
 */
export function createPanHubClient(api, pluginId = "PanHub") {
  const ensureApi = () => {
    if (!api || (typeof api.get !== "function" && typeof api.post !== "function")) {
      throw new Error("宿主 API 实例不可用");
    }
  };

  const client = {
    async get(path, params) {
      ensureApi();
      const url = buildPluginPath(path, pluginId);
      const res = params ? await api.get(url, { params }) : await api.get(url);
      return unwrapResponse(res);
    },

    async post(path, body = {}, options) {
      ensureApi();
      const url = buildPluginPath(path, pluginId);
      const res = options ? await api.post(url, body, options) : await api.post(url, body);
      return unwrapResponse(res);
    },

    async del(path, params) {
      ensureApi();
      const url = buildPluginPath(path, pluginId);
      if (typeof api.delete === "function") {
        const res = params ? await api.delete(url, { params }) : await api.delete(url);
        return unwrapResponse(res);
      }
      if (typeof api.request === "function") {
        const res = await api.request({ method: "DELETE", url, params });
        return unwrapResponse(res);
      }
      throw new Error("宿主 API 不支持 DELETE 方法");
    },

    /**
     * 获取网盘榜单发现筛选元数据
     */
    async getDiscoverMeta() {
      return client.get("discover/meta");
    },

    /**
     * 实时多维筛选查询豆瓣 / TMDB 网盘榜单
     */
    async queryDiscover(params = {}) {
      return client.get("discover", params);
    },

    /**
     * 生成 115 扫码登录二维码
     * @param {{ account_id?: string, name?: string, client_type?: string }} payload
     */
    async generateP115Qr(payload = {}) {
      const body = {
        account_id: payload.account_id || "",
        name: payload.name || "115网盘",
        client_type: payload.client_type || "alipaymini",
      };
      return client.post("auth/p115/qrcode", body);
    },

    /**
     * 浏览网盘远程目录
     * @param {{ account_id?: string, provider?: string, parent_id?: string, path?: string, limit?: number, offset?: number }} params
     */
    async browseCloudDirs(params = {}) {
      return client.get("browse/cloud", params);
    },

    /**
     * 浏览本地服务器目录
     * @param {{ path?: string }} params
     */
    async browseLocalDirs(params = {}) {
      return client.get("browse/local", params);
    },

    /**
     * 获取级联删除运行状态与熔断信息
     */
    async getCascadeDeleteStatus() {
      return client.get("cascade-delete/status");
    },

    /**
     * 查询级联删除审计日志（支持状态/触发源筛选与分页）
     * @param {{ status?: string, trigger_source?: string, page?: number, page_size?: number }} params
     */
    async getCascadeDeleteLogs(params = {}) {
      const cleaned = {};
      if (params.status) cleaned.status = params.status;
      if (params.trigger_source) cleaned.trigger_source = params.trigger_source;
      if (params.page != null) cleaned.page = params.page;
      if (params.page_size != null) cleaned.page_size = params.page_size;
      return client.get("cascade-delete/logs", cleaned);
    },

    /**
     * 执行级联删除安全演练（Dry-Run）
     * @param {string | { path: string }} pathOrPayload
     */
    async dryRunCascadeDelete(pathOrPayload) {
      const body =
        pathOrPayload && typeof pathOrPayload === "object"
          ? pathOrPayload
          : { path: String(pathOrPayload || "") };
      return client.post("cascade-delete/dry-run", body);
    },

    /**
     * 解除级联删除批量熔断暂停状态
     */
    async resetCascadeBreaker() {
      return client.post("cascade-delete/reset-breaker", {});
    },
  };

  return client;
}

/**
 * 独立导出的便捷 API 包装函数
 */
export function getDiscoverMeta(api, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).getDiscoverMeta();
}

export function queryDiscover(api, params = {}, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).queryDiscover(params);
}

export function generateP115Qr(api, payload = {}, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).generateP115Qr(payload);
}

export function browseCloudDirs(api, params = {}, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).browseCloudDirs(params);
}

export function browseLocalDirs(api, params = {}, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).browseLocalDirs(params);
}

export function getCascadeDeleteStatus(api, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).getCascadeDeleteStatus();
}

export function getCascadeDeleteLogs(api, params = {}, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).getCascadeDeleteLogs(params);
}

export function dryRunCascadeDelete(api, pathOrPayload, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).dryRunCascadeDelete(pathOrPayload);
}

export function resetCascadeBreaker(api, pluginId = "PanHub") {
  return createPanHubClient(api, pluginId).resetCascadeBreaker();
}

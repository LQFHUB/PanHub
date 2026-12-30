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
 * 构造 MoviePilot 宿主同源图片代理 URL（避免豆瓣/TMDB 防盗链或跨域问题）
 */
export function proxyImageUrl(url) {
  const raw = String(url || "").trim();
  if (!raw) return "";
  if (raw.startsWith("/api/v1/system/img/")) return raw;
  if (/^https?:\/\//i.test(raw)) {
    return `/api/v1/system/img/false?imgurl=${encodeURIComponent(raw)}`;
  }
  return raw;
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

  return {
    async get(path, params) {
      ensureApi();
      const url = buildPluginPath(path, pluginId);
      const res = params ? await api.get(url, { params }) : await api.get(url);
      return unwrapResponse(res);
    },

    async post(path, body = {}) {
      ensureApi();
      const url = buildPluginPath(path, pluginId);
      const res = await api.post(url, body);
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
  };
}

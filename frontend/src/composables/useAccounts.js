// SPDX-License-Identifier: GPL-3.0-or-later
import { ref } from "vue";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";

export function useAccounts(getApi, getPluginId) {
  const accounts = ref([]);
  const loading = ref(false);
  const busyAccountId = ref("");
  const checkinLoading = ref(false);

  const client = () => {
    const api = typeof getApi === "function" ? getApi() : getApi;
    const pluginId = typeof getPluginId === "function" ? getPluginId() : getPluginId;
    return createPanHubClient(api, pluginId || "PanHub");
  };

  async function fetchAccounts() {
    loading.value = true;
    try {
      const data = await client().get("accounts");
      accounts.value = Array.isArray(data?.accounts) ? data.accounts : [];
      return accounts.value;
    } finally {
      loading.value = false;
    }
  }

  async function importCookie(accountId, { cookie, user_agent = "", validate = true, name, provider } = {}) {
    busyAccountId.value = accountId;
    try {
      const payload = {
        cookie,
        user_agent,
        validate,
      };
      if (name !== undefined && name !== null && String(name).trim()) {
        payload.name = String(name).trim();
      }
      if (provider !== undefined && provider !== null && String(provider).trim()) {
        payload.provider = String(provider).trim();
      }
      return await client().post(`accounts/${encodeURIComponent(accountId)}/cookie`, payload);
    } finally {
      busyAccountId.value = "";
    }
  }

  async function refreshAccount(accountId) {
    busyAccountId.value = accountId;
    try {
      const data = await client().post(`accounts/${encodeURIComponent(accountId)}/refresh`, {});
      await fetchAccounts().catch(() => {});
      return data;
    } finally {
      busyAccountId.value = "";
    }
  }

  async function deleteAccount(accountId) {
    busyAccountId.value = accountId;
    try {
      const data = await client().del(`accounts/${encodeURIComponent(accountId)}`);
      accounts.value = accounts.value.filter((a) => a.id !== accountId);
      return data;
    } finally {
      busyAccountId.value = "";
    }
  }

  async function triggerCheckin(accountId = null) {
    checkinLoading.value = true;
    if (accountId) busyAccountId.value = accountId;
    try {
      return await client().post("checkin/p115", {
        account_id: accountId || null,
      });
    } finally {
      checkinLoading.value = false;
      busyAccountId.value = "";
    }
  }

  return {
    accounts,
    loading,
    busyAccountId,
    checkinLoading,
    fetchAccounts,
    importCookie,
    refreshAccount,
    deleteAccount,
    triggerCheckin,
    extractErrorMessage,
  };
}

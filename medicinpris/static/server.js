"use strict";
// Used by "python -m medicinpris serve": medicines are kept in the local database.
const backend = (() => {
  async function api(method, path, body) {
    let response;
    try {
      response = await fetch("api/" + path, { method,
        ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
    } catch {
      throw new Error("Programmet svarer ikke. Er det stadig startet?");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Tjek, at felterne er udfyldt rigtigt.");
    }
    return data;
  }
  return {
    status: () => api("GET", "status"),
    medicines: () => api("GET", "medicines"),
    search: (q) => api("GET", "search?q=" + encodeURIComponent(q)),
    add: (pack, stock) => api("POST", "medicines", { ...stock, vnr: pack.vnr }),
    change: (id, stock) => api("PUT", `medicines/${id}`, stock),
    bought: (id, pack, packs) => api("POST", `medicines/${id}/bought`, { vnr: pack.vnr, packs }),
    remove: (id) => api("DELETE", `medicines/${id}`),
    update: () => api("POST", "update"),
  };
})();

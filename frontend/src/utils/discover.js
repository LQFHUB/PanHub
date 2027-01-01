// SPDX-License-Identifier: GPL-3.0-or-later
export function embyLibraryNames(item) {
  const values = Array.isArray(item?.emby_library_names) ? item.emby_library_names : [];
  return [...new Set(values.filter((value) => typeof value === "string").map((value) => value.trim()).filter(Boolean))];
}

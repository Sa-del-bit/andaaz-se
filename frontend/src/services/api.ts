import type { ConfigReadinessResponse, HealthResponse } from "../types";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api"
).replace(/\/+$/, "");

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`);
  if (!response.ok) {
    throw new Error(`Request failed (${response.status}): ${response.statusText}`);
  }
  return (await response.json()) as T;
}

export const api = {
  baseUrl: API_BASE_URL,
  getHealth: () => getJson<HealthResponse>("/health"),
  getConfigReadiness: () => getJson<ConfigReadinessResponse>("/health/config"),
};

import { createContext, useContext } from "react";
import type { AppState, CalibrationResponse, SettingsData, Zone } from "./types";

export interface AppContextValue {
  state: AppState;
  zones: Zone[];
  calibration: CalibrationResponse;
  settings: SettingsData;
  version: string;
  authRequired: boolean;
  refreshBootstrap: () => Promise<void>;
  syncState: () => Promise<void>;
  logout: () => Promise<void>;
}

export const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp debe usarse dentro de AppContext");
  return ctx;
}

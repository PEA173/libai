import { useMemo } from "react"
import type { PlatformInfo } from "@/reader/providers/types"

/**
 * 平台检测 hook — 统一替代组件内直接检测 window.__TAURI__
 *
 * @example
 * const { isTauri, isDemo, isWeb } = usePlatform()
 */
export function usePlatform(): PlatformInfo {
  return useMemo(() => {
    const isDesktopShell =
      typeof window !== "undefined" &&
      ("__TAURI__" in window ||
        "__TAURI_INTERNALS__" in window ||
        (window as unknown as { __LIZUI_SHELL__?: { kind?: string } }).__LIZUI_SHELL__?.kind === "electron")
    const isDemo =
      !isDesktopShell &&
      typeof window !== "undefined" &&
      window.location.pathname.startsWith("/demo")
    const isWeb = !isDesktopShell && !isDemo
    return { isTauri: isDesktopShell, isDemo, isWeb }
  }, [])
}

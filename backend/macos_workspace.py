"""macOS workbench capabilities and platform-specific commands."""
from backend.workspace import Workspace


class MacWorkspace(Workspace):
    def dispatch(self, command, payload=None):
        native = self._account_views is not None
        if command == "openEmbedded" and not native:
            command = "openAccount"
        unsupported = {"screenshot", "arrange", "detach", "collectWindows", "pinWindow", "checkUpdate", "installUpdate"}
        if not native:
            unsupported.update({"refreshQuota", "refreshAllQuotas", "navigateEmbedded", "openBookmark", "handoff",
                                "resources", "useSkillInMuse"})
        if command in unsupported:
            return {"ok": False, "error": "macOS 开发版暂未实现此功能；可使用账号工作台和独立浏览器。"}
        return super().dispatch(command, payload)

    def _copy_workspace(self, payload):
        from uuid import uuid4
        from backend import continuity
        from backend.store import load, write_json
        if not self.choose_destination:
            raise ValueError("请从桌面工作台导出。")
        workspace = load(self.data_dir)
        if self.quota_progress or self.proxies.progress or any(self.accounts.active(key) for key in workspace["accounts"]):
            raise ValueError("请先关闭账号窗口并等待检测完成。")
        folder = self.choose_destination()
        if not folder:
            return "已取消复制。"
        destination = folder / continuity.DATA_NAME
        def isolate(stage):
            for parent in (stage / "profiles", stage / "profile-backups"):
                for path in parent.glob("*/webkit/store.json"):
                    write_json(path, {"identifier": str(uuid4())})
                    path.with_name("cookies.bin").unlink(missing_ok=True)
        count = continuity.copy_workspace(self.data_dir, destination, prepare_copy=isolate)
        return f"已复制并校验 {count} 个文件到 {destination}。WebKit 登录数据由系统单独管理，副本中的内嵌账号需要重新登录。"

    def _resources(self, payload):
        import AppKit
        views = self._account_views
        screens = views._invoke(lambda: [
            {"id": str(index), "area": [int(screen.visibleFrame().origin.x), int(screen.visibleFrame().origin.y),
                                        int(screen.visibleFrame().size.width), int(screen.visibleFrame().size.height)],
             "primary": index == 0}
            for index, screen in enumerate(AppKit.NSScreen.screens())])
        with self._resources_lock:
            return {**self.meter.sample(), "screens": screens, "previous": [], "pinned": []}

    def _snapshot(self, value, **kwargs):
        result = super()._snapshot(value, **kwargs)
        target = result.get("snapshot", result.get("changes", result))
        native = self._account_views is not None
        target["platform"] = "darwin"
        target["capabilities"] = {"embeddedBrowser": native, "automaticQuota": native, "selfUpdate": False,
                                  "windowArrangement": False, "screenshot": False}
        if "ui" in target:
            target["ui"] = {**target["ui"], "autoUpdate": False}
            if not native:
                target["ui"]["autoQuota"] = False
        return result

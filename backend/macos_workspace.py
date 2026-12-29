"""First macOS milestone: shared workbench with isolated external browsers."""
from backend.workspace import Workspace


class MacWorkspace(Workspace):
    def dispatch(self, command, payload=None):
        # Keep launch requests inside Workspace's locking and exit verification.
        if command == "openEmbedded":
            command = "openAccount"
        unsupported = {
            "refreshQuota", "refreshAllQuotas", "screenshot", "arrange", "detach",
            "collectWindows", "pinWindow", "navigateEmbedded", "openBookmark", "handoff", "resources",
            "useSkillInMuse", "checkUpdate", "installUpdate",
        }
        if command in unsupported:
            return {"ok": False, "error": "macOS 开发版暂未实现此功能；账号请使用独立浏览器，Skill 可复制或导出。"}
        return super().dispatch(command, payload)

    def _snapshot(self, value, **kwargs):
        result = super()._snapshot(value, **kwargs)
        target = result.get("snapshot", result.get("changes", result))
        target["platform"] = "darwin"
        target["capabilities"] = {"embeddedBrowser": False, "automaticQuota": False, "selfUpdate": False}
        if "ui" in target:
            target["ui"] = {**target["ui"], "autoUpdate": False, "autoQuota": False}
        return result

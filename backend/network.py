"""Platform-specific outbound network checks for the Mihomo relay."""
import subprocess
import sys

if sys.platform == "win32":
    from backend.windows_network import outbound_network, mihomo_network_config
else:
    def outbound_network():
        if sys.platform != "darwin":
            raise ValueError("此平台尚未支持出站路由检测。")
        try:
            result = subprocess.run(["/sbin/route", "-n", "get", "default"],
                                    capture_output=True, text=True, timeout=3, check=True)
            interface = next((line.split(":", 1)[1].strip() for line in result.stdout.splitlines()
                              if line.strip().startswith("interface:")), "")
        except (OSError, subprocess.SubprocessError):
            interface = ""
        return {"tun": interface.startswith(("utun", "tun", "tap")), "interface": interface}

    def mihomo_network_config():
        network = outbound_network()
        # Do not guess a physical route or silently create a loop under VPN/TUN.
        if network["tun"] or not network["interface"]:
            raise ValueError("macOS 开发版尚未支持 VPN/TUN 下的 Mihomo 出站绑定，请关闭 TUN 后重试或使用手动代理。")
        return {"interface-name": network["interface"]}

export function initNotifications({ $, api, toast, openNotificationChat, syncChats }) {
  const status = $("#pushStatus");
  const toggle = $("#pushSwitch");
  const test = $("#pushTest");
  const style = $("#pushStyle");
  const preferences = $("#pushPreferences");
  let savedStyle = "private";
  const worker = navigator.serviceWorker;
  let registration, key, subscription;

  if (worker) {
    const release = $("#releaseStatus");
    const page = release.dataset.release;
    const checkRelease = () => worker.controller?.postMessage({ type: "release" });
    worker.addEventListener("controllerchange", checkRelease);
    worker.addEventListener("message", event => {
      if (event.source === worker.controller && event.data?.release) {
        const ready = Number(event.data.release.slice(1)) > Number(page.slice(1));
        release.toggleAttribute("data-ready", ready);
        (release.querySelector?.("span") || release).textContent = ready ? "刷新更新" : "检查更新";
      }
      if (event.data?.updatedChat) syncChats(event.data.updatedChat);
      if (event.data?.chat) openNotificationChat(event.data.chat).catch(error => toast(error.message));
    });
    checkRelease();
    worker.register("/sw.js").then(async reg => {
      release.hidden = false;
      release.onclick = async () => {
        // Never reload an open chat or draft without an explicit tap.
        if (release.hasAttribute("data-ready")) return location.reload();
        release.disabled = true;
        try {
          await reg.update();
          checkRelease();
          if (release.hasAttribute("data-ready")) return;
          const installing = reg.installing;
          if (!installing) {
            toast(reg.waiting ? "新版正在启用" : "已是最新版本 · " + page);
            return;
          }
          toast("正在下载新版，完成后可点「刷新更新」");
          installing.addEventListener("statechange", () => {
            if (installing.state === "redundant") toast("更新未完成，已保留当前版本");
          });
        } catch {
          toast("暂时无法检查更新，请稍后再试");
        } finally {
          release.disabled = false;
        }
      };
      const old = await worker.getRegistration("/assets/");
      if (old?.scope === location.origin + "/assets/") await old.unregister();
    }).catch(error => toast("小家后台未启动：" + error.message));
  }

  function update() {
    preferences.hidden = !subscription;
    style.value = savedStyle;
    toggle.hidden = false;
    toggle.textContent = subscription ? "关闭本机通知" : "开启通知";
    test.hidden = !subscription;
    status.textContent = subscription ? "已开启，可发送一条测试通知。" : "这台设备还没有开启通知。";
  }

  function request(path, method, data) {
    return api("/api/push/" + path, {method, body: JSON.stringify(data)});
  }

  $("#openPush").onclick = async () => {
    $("#pushSheet").showModal();
    preferences.hidden = toggle.hidden = test.hidden = true;
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
      (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (ios && !navigator.standalone && !matchMedia("(display-mode: standalone)").matches) {
      status.textContent = "请在 Safari 点分享 → 添加到主屏幕，再从桌面打开小家开启通知。";
      return;
    }
    if (!worker || !window.PushManager || !window.Notification) {
      status.textContent = "当前浏览器不支持推送。请使用 HTTPS，iPhone 需 iOS 16.4 或更新版本。";
      return;
    }
    if (Notification.permission === "denied") {
      status.textContent = "通知权限已关闭，请在系统设置中允许 Casper 小家发送通知。";
      return;
    }
    status.textContent = "正在检查这台设备…";
    try {
      registration = await worker.getRegistration("/");
      if (!registration?.active) throw new Error("后台还没准备好，请稍后重新打开此面板");
      const encoded = (await api("/api/push/key")).key.replaceAll("-", "+").replaceAll("_", "/");
      key = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
      subscription = await registration.pushManager.getSubscription();
      if (subscription) savedStyle = (await request("subscription", "PUT", subscription)).style;
      update();
    } catch (error) { status.textContent = error.message; }
  };

  toggle.onclick = async () => {
    toggle.disabled = true;
    try {
      if (subscription) {
        await request("subscription", "DELETE", {endpoint: subscription.endpoint});
        await subscription.unsubscribe();
        subscription = null;
      } else {
        const device = await registration.pushManager.subscribe({
          userVisibleOnly: true, applicationServerKey: key,
        });
        savedStyle = (await request("subscription", "PUT", device)).style;
        subscription = device;
      }
      update();
    } catch (error) { status.textContent = "通知设置失败：" + error.message; }
    finally { toggle.disabled = false; }
  };

  style.onchange = async () => {
    if (!subscription) return;
    if (style.value !== "private" && !confirm("锁屏上可能显示聊天内容。要在这台设备上启用吗？")) {
      style.value = savedStyle;
      return;
    }
    toggle.disabled = style.disabled = true;
    try {
      savedStyle = (await request("style", "PUT", { endpoint: subscription.endpoint, style: style.value })).style;
      status.textContent = "这台设备的锁屏设置已保存。";
    } catch (error) {
      style.value = savedStyle;
      status.textContent = error.message;
    } finally { toggle.disabled = style.disabled = false; }
  };

  test.onclick = async () => {
    test.disabled = true;
    status.textContent = "正在发送…";
    try {
      await request("test", "POST", {endpoint: subscription.endpoint});
      status.textContent = "推送服务已接收，请查看系统通知。";
    } catch (error) { status.textContent = error.message; }
    finally { test.disabled = false; }
  };
}

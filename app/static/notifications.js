export function initNotifications({ $, api, toast, openNotificationChat, syncChats }) {
  const status = $("#pushStatus");
  const toggle = $("#pushSwitch");
  const test = $("#pushTest");
  const worker = navigator.serviceWorker;
  let registration, key, subscription;

  if (worker) {
    worker.register("/sw.js").then(async () => {
      const old = await worker.getRegistration("/assets/");
      if (old?.scope === location.origin + "/assets/") await old.unregister();
    }).catch(error => toast("小家后台未启动：" + error.message));
    worker.addEventListener("message", event => {
      if (event.data?.updatedChat) syncChats(event.data.updatedChat);
      if (event.data?.chat) openNotificationChat(event.data.chat).catch(error => toast(error.message));
    });
  }

  function update() {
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
    toggle.hidden = test.hidden = true;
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
      if (subscription) await request("subscription", "PUT", subscription);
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
        await request("subscription", "PUT", device);
        subscription = device;
      }
      update();
    } catch (error) { status.textContent = "通知设置失败：" + error.message; }
    finally { toggle.disabled = false; }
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

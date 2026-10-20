// static/sw.js - ResiFix Background Service Worker

self.addEventListener("push", function (event) {
    let data = {
        title: "ResiFix Update",
        body: "Your residence maintenance report status has changed.",
        icon: "/static/images/logo.jpg",
        url: "/student"
    };

    if (event.data) {
        try {
            data = JSON.parse(event.data.text());
        } catch (err) {
            data.body = event.data.text();
        }
    }

    const options = {
        body: data.body,
        icon: data.icon || "/static/images/logo.jpg",
        badge: "/static/images/logo.jpg",
        vibrate: [200, 100, 200],
        data: {
            url: data.url || "/student"
        }
    };

    event.waitUntil(
        self.registration.showNotification(data.title, options)
    );
});

self.addEventListener("notificationclick", function (event) {
    event.notification.close();
    const targetUrl = (event.notification.data && event.notification.data.url) || "/student";

    event.waitUntil(
        clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (clientList) {
            for (const client of clientList) {
                if (client.url.includes(targetUrl) && "focus" in client) {
                    return client.focus();
                }
            }
            if (clients.openWindow) {
                return clients.openWindow(targetUrl);
            }
        })
    );
});
# Stream Lights
Let Twitch viewers change a studio light already connected to Home Assistant. A viewer can type `!bg red`, `!bg green` or `!bg blue`. Each channel accepts one color command per minute. A single Cheer of at least 100 Bits turns the light bright blue for four seconds, then restores its previous color, brightness or off state. A manual color change during the flash takes precedence.

## Connect a channel
You need Home Assistant 2026.11 or later, a color-capable light, a Twitch broadcaster account and outbound internet access to Twitch. The integration runs inside Home Assistant and uses its light services directly. The broadcaster must be able to receive Cheers for the Bits effect.

<!-- HACS_HIDE -->
Open [Stream Lights in the Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ywdagency&repository=stream-lights-ha&category=integration). While catalog review is pending you can also use **Settings → Marketplace → Add from link** and enter `https://github.com/ywdagency/stream-lights-ha`. Install the integration and follow the setup or restart prompt shown by Home Assistant.
<!-- HACS_SHOW -->

Open **Settings → Devices & services → Add integration → Stream Lights** if setup does not open automatically. Select your light. Open the Twitch activation page shown in setup, enter the code, and approve **Stream Lights for HA** while signed in to your own broadcaster account. Return to Home Assistant and submit. A separate entry connects each broadcaster; choose a different light for each channel. Choose **Configure** on an entry to change its light.

Send `!bg green` in your channel chat to check the connection. Commands also accept Russian and Ukrainian color names. Twitch grants read access to chat and Cheers. Home Assistant keeps authorization in its local config entry. Treat configuration backups as private. Remove the entry to stop the listener and revoke the grant in your Twitch account's Connections settings to withdraw Twitch access. Use one Stream Lights installation per channel to avoid duplicate effects.

## Подключение на русском
Установите Stream Lights через Marketplace. В разделе **Настройки → Устройства и службы** добавьте интеграцию **Stream Lights**, выберите цветную лампу и подтвердите код на сайте Twitch под аккаунтом стримера. Вернитесь в Home Assistant и нажмите «Отправить». Для проверки напишите в чате `!bg green`. Выбрать другую лампу можно через **Настроить**.

The [Windows, Docker and Home Assistant OS app editions](https://github.com/ywdagency/stream-lights) are available separately. The integration code is MIT-licensed. The lightbulb icon is from [Lucide](https://lucide.dev) and its license accompanies the image.

<div align="center">

<img src="assets/zeta.png" alt="ZETA banner">

### A private server implementation for discontinued mobile game LINEZETA

</div>

> [!IMPORTANT]
> This projects supports the latest version (1.5.2.0) of the Android LINEZETA client.
>
> No support or testing is currently planned for the iOS version of the game.

## *What is LINEZETA?*

LINEZETA was a mecha puzzle game developed by South Korean company NKOONSTAR and released on mobile devices (Android and iOS) around 2013. It has a similar gameplay to games like [Puzzle & Dragons](https://en.wikipedia.org/wiki/Puzzle_%26_Dragons). 

In 2015, the game was shutdown and removed from app stores.

## Highlights

- **100% coverage** of all server-side functions.
- **Administrator panel**: Allows you to manage all players on your server (resources, robots, pilots, VIP), events/login rewards, coupons, lobby pictures, send mails with gifts, see the rankings, send chat messages, etc. from a web page.
- **Client patcher**: Modifies a [legitimate 1.5.2.0 LINEZETA APK](client/LINEZETA_1.5.2.0.apk) to connect to the new server.
- The in-game purchases that required real money (gem stones, VIP, etc.) are now **completely free**.

> [!NOTE]
> The only left out server-side commands are those related to [Kakao](https://www.kakaocorp.com/), along with GM/admin and test actions (which are superseded by the Administrator panel).

### Screenshot of the administrator panel

![Administrator panel](assets/admin-panel.png)

## Install

### Server

Requirements: Python 3. No other packages.

1. Get the repository: `git clone https://github.com/nachtreiher/zeta.git`
2. Start the server: `python server/run_server.py`
3. The game uses these ports: 80 (game files), 8181 (login), 8182 (game) and 6060 (chat). Open them in your firewall.
4. The administrator panel is at http://127.0.0.1:8190/ (only on the server computer).

> [!NOTE]
> On Linux, port 80 needs root permissions.

### Client

Requirements: Python 3, a JDK (for `keytool`) and the Android SDK build-tools (for `zipalign` and `apksigner`).
Android Studio installs the last two.

1. Make the APK. Give the IP address or the domain name of your server:
   `python client/patch_apk.py --host 192.168.1.70`
   This writes `LINEZETA_zeta.apk`. Run `python client/patch_apk.py --help` to see all options.
2. Remove the original LINEZETA app from the phone, if it is installed.
3. Install `LINEZETA_zeta.apk` on the phone.
4. Start the game. On the first start, it downloads about 210 MB of game files from the server.

> [!NOTE]
> On Android 14 and newer, install the patched APK from a computer:
>
> `adb install --bypass-low-target-sdk-block LINEZETA_zeta.apk`

Limits:

- The host name (with `:port` if the game-file port is not 80) can have at most 21 characters.
- The ports 8181, 8182 and 6060 cannot be changed.
- The game has only 32-bit code. Phones that run only 64-bit apps cannot run it.
- The script makes a signing key (`client/zeta.keystore`) on the first run. Keep it: a new APK signed with the
  same key installs over the old one.

## Credits

- [**PDALIFE**](https://pdalife.com/), for providing the [cached files](https://pdalife.com/linezeta-android-a6548.html) from the latest version of the game.
- This project made use of [**Claude**](https://claude.ai/), Anthropic's AI assistant.

## Legal

ZETA is an independent project, not affiliated or endorsed by NKOONSTAR Co., Ltd. For the sake of archival purposes, and also ease of setup, this repository hosts the original files used by the game. 
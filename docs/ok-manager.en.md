# Installing and updating ok-sp with OK-Manager

[OK-Manager](https://github.com/ok-oldking/ok-manager/releases/latest) is a separate upstream app. It lists this project from **v0.1.57**. Labels below are from OK-Manager v0.1.59's English UI strings and have not been walked through on a real PC. The full Chinese guide is in [ok-manager.md](ok-manager.md).

1. **Check the version** under **About** → **Version**. From v0.1.51 to v0.1.56, the catalog entry **OK-SP (Silver Palace)** (Chinese UI: 「OK-SP（白银之城助手）」) is Els00Qan's project, not this one. Older versions do not list Silver Palace. To update OK-Manager itself, click **Check for Updates** in **About**, then **Update & Restart**; installed projects and settings are kept. You can also download the `-setup.exe` file from its latest release.
2. **Add the project.** On **Projects**, click **Add Project** → **Built-in project…** and choose **Silver Palace ok-sp (Xicheng-Z)**. Two projects are named ok-sp, so check the author in brackets. This one is Xicheng-Z; **Silver Palace ok-sp (Els00Qan)** is a different project, and so is **Silver Palace ok-spa (yiboTvT)**.
3. **Check for an existing installation.** Choose **Use Existing Local Install** with the original folder to retain your settings.
4. **Choose a source.** These are the three common choices; OK-Manager may also list net-disk or local Git options. **Download from GitHub** is free and installs stable releases only. **Download from MirrorChyan** needs a CDK and uses the `stable` channel. If ok-sp is already on your PC, choose **Use Existing Local Install** and select the folder with `ok-sp.exe`. Nothing is downloaded, online updates still work, and your settings stay in that folder.
5. **Open the app once.** Click **Open UI** to finish first-run setup and check that it connects to the game window.
6. **Turn on updates.** Expand the project card (tooltip "Show or hide project options") and tick **Update before run**. OK-Manager then checks for and installs updates before manual and queued runs. Turn on **In queue** to add it to the queue. To update by hand, click **Check All Updates** on **Projects**; when updates are found the button changes to **Update All (N)**, and a second click installs them. You can also click **Update** on the card when a new version is available.

| What to update | Where |
| --- | --- |
| OK-Manager itself | **About** → **Check for Updates** → **Update & Restart**; installed projects and settings are kept |
| ok-sp in OK-Manager | **Update before run** or **Update** on the card; **Check All Updates** → **Update All (N)** on **Projects** |
| ok-sp run without OK-Manager | ok-sp's own About page |

Updating OK-Manager does not update ok-sp, and updating ok-sp does not update OK-Manager.

If there is no **Update before run** option, check in this order: the OK-Manager version; whether ok-sp was added as a **Custom script…** (custom scripts are not updated; add it again as a built-in project, preferring **Use Existing Local Install** with the original folder as in step 3); whether the card is the Xicheng-Z project; and whether an existing local install should be added with **Use Existing Local Install**.

- You never need to delete an old folder or extract a new package over it.
- GitHub and MirrorChyan install into a new folder. Your existing settings stay in the original folder.
- To take an old card off the list:
  - Built-in card: **Uninstall** → **Keep files**. This removes only OK-Manager's settings and queue settings for it and keeps every file in the install folder.
  - Custom-script card: the button is **Remove**. It takes the script off the list and keeps the file.
  - **Never choose Delete files**, especially for a card added with **Use Existing Local Install**. It permanently deletes the original folder, including its settings.

OK-Manager does not show beta builds. Current beta tags are named `vX.Y.Z-beta.N` and are marked Pre-release and titled 「测试版」 on GitHub (the older v0.0.19 to v0.0.24 prereleases have no `-beta` suffix). OK-Manager's GitHub source sets `includePrereleases: false` and its MirrorChyan source uses the `stable` channel, so the newest version it shows is the [latest stable release](https://github.com/Xicheng-Z/ok-sp/releases/latest). To try a beta:

1. Install the beta in its own folder.
2. Download `ok-sp-win32-Windows-full-vX.Y.Z-beta.N.zip` from a Pre-release on [Releases](https://github.com/Xicheng-Z/ok-sp/releases). A manual install needs only this ZIP; the other assets on the page (the update index, checksums and sometimes task recordings) do not need to be installed. To verify the download, use `SHA256SUMS.txt` on the same page.
3. Extract it with its internal paths into a new empty folder, not into OK-Manager's install folder or an existing ok-sp folder. The ZIP has its own `ok-sp` folder, so you get:

   ```text
   <new folder>\ok-sp\ok-sp.exe   start here
   <new folder>\ok-sp\data\       program files, Python and settings; do not start anything in here
   ```

4. Close the running ok-sp, then start `<new folder>\ok-sp\ok-sp.exe`.

Keep the beta separate from the stable release. Start the beta manually and leave it out of OK-Manager.

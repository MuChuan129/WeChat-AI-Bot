# WeChat AI Bot · Douling

A Windows desktop assistant for one WeChat group. It supports image questions, document generation, web searches and Chinese voice replies. The interface is in Chinese.

[Windows x64 downloads, checksums and licenses (v2.30)](https://github.com/MuChuan129/WeChat-AI-Bot/releases/tag/v2.30) · [Build notes](Build.md)

Use v2.30 only in an isolated test group, with synthetic content and the informed consent of everyone involved. Do not enable listening in real groups: an adjacent file, voice message or image from another participant may be mistaken for the questioner's attachment and sent to the selected model. No actual disclosure has been observed.

1. Download the MSI or portable EXE along with `Notices.txt` and `ThirdPartyLicenses-v2.30.zip`. Verify the unsigned download against `SHA256SUMS.txt` on the release page. Install the MSI or open the portable executable on Windows x64.
2. Open a uniquely named test group in desktop WeChat. Enter its exact name and total membership including the bot (3–500).
3. Bind your own WeChat ID, sign in with your model account, review the selection and start listening manually in that test group only. Use a new synthetic message to mention the bot.
4. Stop listening before switching to another isolated test group. Keep desktop controls off unless both designated members have been verified locally.

Inform participants before enabling the bot. Selected text, images and files may reach external services. Replies are visible to the whole group. This unofficial client uses Windows UI Automation and may stop working after WeChat updates. Optional Serena synthesis requires a compatible NVIDIA GPU. Native voice notes require VB-CABLE.

# WeChat AI Bot · Douling

A Windows desktop assistant for one WeChat group. It supports image questions, document generation, web searches and Chinese voice replies. The interface is in Chinese.

[Windows installer](https://github.com/MuChuan129/WeChat-AI-Bot/releases/latest/download/WeChat-AI-Bot-Setup.msi) · [Portable EXE](https://github.com/MuChuan129/WeChat-AI-Bot/releases/latest/download/WeChat-AI-Bot.exe) · [Build notes](Build.md)

1. Verify the unsigned download against the release checksums. Install the MSI or open the portable executable on Windows x64.
2. Open a uniquely named test group in desktop WeChat. Enter its exact name and total membership including the bot (3–500).
3. Bind your own WeChat ID, sign in with your model account, review the selection and start listening manually. Mention the bot in a new message.
4. Stop listening to switch groups. Keep desktop controls off unless both designated members have been verified locally.

Inform participants before enabling the bot. Selected text, images and files may reach external services. Replies are visible to the whole group. This unofficial client uses Windows UI Automation and may stop working after WeChat updates. Optional Serena synthesis requires a compatible NVIDIA GPU. Native voice notes require VB-CABLE.

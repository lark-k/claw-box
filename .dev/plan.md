# Development plan

## Connect to Box after pairing

- After a user-initiated pairing succeeds and the box model is ready, close the setup UI, return to the same conversation, and briefly show **Quantum 盒子已连接**.
- If pairing started in Settings, close the entire Settings window after the model is ready.
- If pairing fails, keep the setup open and show the error so the user can retry.
- Automatic reconnects leave the current screen in place.

## Simplify the box setup flow

Use Chinese UI text. Show three labeled steps at the top of **连接盒子**. Highlight the current step and use a green check for each completed step. Show the controls needed for the current step and use a spinner for work of unknown duration.

1. **选择连接方式**. Offer **有线连接** and **无线连接** with a brief description of each.
2. **连接盒子**. For wired setup, show the cable instructions and the **盒子管理员密码** field. For wireless setup, scan automatically, show the nearby boxes, and prefill **电脑当前 Wi-Fi** when available. Show **正在搜索附近的盒子…** during discovery and **正在连接盒子…** during pairing.
3. **准备 AI 模型**. Automatically connect to the box’s model gateway, fetch the model list, and select an available model for chat. Show **正在准备 AI 模型…** while this runs. The check ends when a model is available and selected. It requires no test prompt or user input.

Keep setup open on the failed step, explain what failed in Chinese, and offer a retry. Retry model setup through the existing connection while the tunnel is available. Once an available model is selected, close setup and return to the same conversation from either entry point.

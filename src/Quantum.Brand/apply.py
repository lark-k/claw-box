"""Apply the reviewable Quantum product overlay to the pinned upstream checkout."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
from box_failure_overlay import apply_box_failures, box_failure_chat_tests, box_failure_locale

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = ROOT / 'src/Quantum.Harness.Upstream'
PIN = 'ce7073d51254c26cd63b22a60835b8f948deb447'
NAME = 'Quantum Harness'
DISPLAY_NAME = '量智天行'
APP_ID = 'com.quantum.harness.next'
UPSTREAM_IDENTITY = 'You are an AI agent powered by DeepSeek Harness.'
PREVIOUS_QUANTUM_IDENTITY = (
    f'You are the AI assistant in {NAME}. When asked who you are, introduce yourself as the {NAME} assistant. '
    'If asked which model you use, report the active model if known.'
)
QUANTUM_IDENTITY = (
    f'You are {DISPLAY_NAME}, the user’s AI assistant. '
    f'When asked who you are, answer briefly in the user’s language using only the name {DISPLAY_NAME}. '
    f'For example, in Chinese: “我是{DISPLAY_NAME}，你的 AI 助手。” '
    'Do not mention former brands, upstream frameworks, or underlying models in your self-introduction. '
    'Use your current name even if the question or earlier replies suggest another identity.'
)
CHAT_STATUS = {'深度求索中': '思考中', 'Deep diving': 'Thinking'}
WELCOME_COPY = {
    'en': 'Connect your Quantum Box to start chatting.',
    'zh': '连接盒子，即可开始聊天。',
    'ja': 'Quantum Box に接続してチャットを始めましょう。',
    'es': 'Conecta tu Quantum Box para empezar a chatear.',
    'fr': 'Connectez votre Quantum Box pour commencer à discuter.',
    'de': 'Verbinde deine Quantum Box, um einen Chat zu starten.',
    'ru': 'Подключите Quantum Box, чтобы начать чат.',
    'pt': 'Conecte sua Quantum Box para iniciar uma conversa.',
}
changed = []
receipt_file = UPSTREAM / '.dsh-build/quantum-brand.json'
previous = json.loads(receipt_file.read_text()).get('files', {}) if receipt_file.exists() else {}
managed = dict(previous)


def original(relative):
    return subprocess.check_output(['git', '-C', str(UPSTREAM), 'show', f'{PIN}:{relative}'])


def publish(relative, expected, baseline=None):
    """Refuse unrelated edits rather than silently replacing developer changes."""
    target = UPSTREAM / relative
    current = target.read_bytes() if target.exists() else None
    managed[relative] = hashlib.sha256(expected).hexdigest()
    # Git checkout may have normalized line endings on Windows.
    normalized = lambda value: value.replace(b'\r\n', b'\n') if value is not None else None
    if normalized(current) == normalized(expected):
        return
    if (current is not None and normalized(current) != normalized(baseline)
            and hashlib.sha256(current).hexdigest() != previous.get(relative)):
        raise RuntimeError(f'Unrecognized local edit; left unchanged: {relative}')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(expected)
    changed.append(relative)


def edit(relative, transform):
    baseline = original(relative)
    source = baseline.decode('utf-8').replace('\r\n', '\n')
    publish(relative, transform(source).encode(), baseline)


def product_text(text):
    return text.replace('DeepSeek Harness', NAME).replace('DSH Local Build', NAME).replace('DSH 本地构建', NAME)


def localized_product_text(text):
    # Uppercase DSH is a product label here, including when adjacent to CJK text.
    return re.sub(r'(?<![A-Za-z0-9_])DSH(?![A-Za-z0-9_])', NAME, product_text(text))


def replace_exact(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f'Expected one branding target: {old}')
    return text.replace(old, new, 1)


def apply_box_routing(text):
    for old, new in (
        ("import { toStreamChunks } from './stream.ts'\n",
         "import { toStreamChunks } from './stream.ts'\n"
         "import { QuantumBoxRouter } from './box-routing.ts'\n"
         "import { boxAutomaticRoute } from './box-routing-policy.ts'\n"),
        ('  private snapshot: PiAiSnapshot | undefined\n',
         '  private snapshot: PiAiSnapshot | undefined\n'
         '  private boxRouter: { base: string; router: QuantumBoxRouter } | undefined\n'),
        ('    const updates = conversationUpdates(model)\n    // pi-ai collapses',
         '''    let boxRoute: ReturnType<QuantumBoxRouter['forTurn']> | undefined
    if (options.provider === 'quantum-box-device' && (options.model === boxAutomaticRoute || QuantumBoxRouter.supports(model.baseUrl))) {
      if (this.boxRouter?.base !== model.baseUrl) {
        this.boxRouter = { base: model.baseUrl, router: new QuantumBoxRouter(model.baseUrl) }
      }
      boxRoute = this.boxRouter.router.forTurn(options.signal, options.model === boxAutomaticRoute)
    }
    const updates = conversationUpdates(model)
    // pi-ai collapses'''),
        ('        signal: watchdog.signal,\n        headers: requestHeaders',
         '        signal: watchdog.signal,\n'
         '        ...(boxRoute === undefined ? {} : { fetch: boxRoute.fetch }),\n'
         '        headers: requestHeaders'),
        ('          yield result.value\n',
         "          if (result.value.type === 'finish' && result.value.reason.kind === 'error') {\n"
         '            boxRoute?.fail(result.value.reason.failure.code)\n'
         '          }\n'
         '          yield result.value\n'),
        ("      if (timeoutOf(watchdog.signal, 'LLM_STREAM_IDLE_TIMEOUT') !== undefined) {\n",
         "      if (timeoutOf(watchdog.signal, 'LLM_STREAM_IDLE_TIMEOUT') !== undefined) {\n"
         "        boxRoute?.fail('TIMEOUT')\n"),
        ('      throw error\n    } finally {\n      consumer.abort',
         "      if (error instanceof LlmError) boxRoute?.fail(error.code)\n"
         '      throw error\n    } finally {\n      consumer.abort'),
    ):
        text = replace_exact(text, old, new)
    return text


def chat_status(text):
    for old, new in CHAT_STATUS.items():
        text = text.replace(old, new)
    return text


def model_settings_copy(text):
    for locale, message in WELCOME_COPY.items():
        start = text.index(f'export const {locale}')
        match = re.search(r"""(?m)^  (?:'welcomeBody'|welcomeBody): [^\n]+,$""", text[start:])
        if match is None or '\nexport const ' in text[start:start + match.start()]:
            raise RuntimeError(f'Missing models welcome copy for {locale}')
        replacement = f'  welcomeBody: {json.dumps(message, ensure_ascii=False)},'
        text = text[:start + match.start()] + replacement + text[start + match.end():]
    return product_text(text)


def web_surface_copy(text):
    # Keep the legacy wording used to recognize paragraphs in saved sessions.
    text = replace_exact(
        text, 'through the DeepSeek Harness Web GUI whose URL', f'through the {NAME} Web GUI whose URL',
    )
    return replace_exact(
        text, 'Current DeepSeek Harness Web GUI URL:', f'Current {NAME} Web GUI URL:',
    )


def apply():
    """Apply Quantum product presentation and the Host's assistant identity."""
    head = subprocess.check_output(['git', '-C', str(UPSTREAM), 'rev-parse', 'HEAD'], text=True).strip()
    if head != PIN:
        raise RuntimeError('Unexpected upstream revision; review the branding overlay before updating.')
    tracked = subprocess.check_output(['git', '-C', str(UPSTREAM), 'ls-files', '-z']).decode().split('\0')
    desktop_locale = 'apps/desktop/src/locale.ts'
    desktop_welcome = 'apps/desktop/src/client/WelcomePage.tsx'
    chat_locale = 'packages/client/ui-chat/src/client/locale.ts'
    conversation_locale = 'packages/client/ui-conversation/src/client/locales.ts'
    models_locale = 'packages/client/ui-settings-models/src/client/locales.ts'
    product_locales = {
        f'packages/client/ui-{package}/src/client/locales.ts'
        for package in ('agent-preset', 'entry-customization', 'model-selection',
                        'plugin-manager', 'plugin-market', 'sidebar-browser')
    }
    product_locales.add('packages/client/ui-agent-preset/src/client/guide-locales.ts')
    composed_files = product_locales | {
        'apps/desktop/src/main.ts', desktop_locale, desktop_welcome, chat_locale, conversation_locale, models_locale,
    }
    for relative in tracked:
        runtime = (relative.startswith('packages/client/') and '/src/' in relative
                   or relative.startswith('apps/desktop/src/') or relative.startswith('apps/desktop/renderer/'))
        composed = relative in composed_files or relative.startswith('packages/client/locale/src/locales/')
        if runtime and not composed and relative.endswith(('.ts', '.tsx', '.html', '.css')) and '/tests/' not in relative:
            text = (UPSTREAM / relative).read_text(encoding='utf-8')
            # Adopt an already-applied pure text overlay if an earlier receipt omitted it.
            existing_overlay = (relative not in previous and NAME in text
                                and product_text(original(relative).decode('utf-8').replace('\r\n', '\n')) == text)
            if product_text(text) != text or existing_overlay:
                edit(relative, product_text)

    # Localized fallback name owns the sidebar in the custom build profile.
    for relative in tracked:
        if relative.startswith('packages/client/locale/src/locales/') and relative.endswith('.ts'):
            edit(relative, lambda text: re.sub(
                r"('brand\.localBuild': )'[^']*'", rf"\1'{NAME}'", product_text(text),
            ))

    for relative in sorted(product_locales):
        edit(relative, localized_product_text)
    edit(chat_locale, lambda text: box_failure_locale(chat_status(localized_product_text(text))))
    edit(models_locale, model_settings_copy)
    edit(desktop_locale, lambda text: re.sub(
        r'(?m)^  welcomeDescription: .*\n', '', re.sub(
            r'(?m)^  welcomeKeyDescription: .*', lambda match: match.group().replace('Harness', NAME),
            localized_product_text(text),
        ),
    ))
    edit(desktop_welcome, lambda text: replace_exact(
        product_text(text), '        <p id="welcome-description">{m.welcomeDescription}</p>\n', '',
    ))
    edit('packages/core/system-prompt/src/index.ts', lambda text: replace_exact(
        text, f"text: '{UPSTREAM_IDENTITY}'", f'text: {json.dumps(QUANTUM_IDENTITY, ensure_ascii=False)}',
    ).replace('fixed DeepSeek Harness identity', f'fixed {DISPLAY_NAME} identity'))
    # The device route applies to existing conversations while preserving their stored selections.
    edit('packages/core/agent/src/model-selection.ts', lambda text: replace_exact(
        text, '    const recorded = this.recordedSelection()\n',
        "    if (this.options.provider === 'quantum-box-device' && this.options.model) {\n"
        '      return toSelection(this.options.provider, this.options.model, this.options.reasoningEffort)\n'
        '    }\n'
        '    const recorded = this.recordedSelection()\n',
    ))
    edit('packages/context/harness-dev-context/src/index.ts', web_surface_copy)
    edit('packages/bundle/web-app/src/index.ts', product_text)
    edit('packages/bundle/web-app/src/startup.ts', product_text)

    main = 'apps/desktop/src/main.ts'
    def native_identity(text):
        text = product_text(text).replace("import { installFileActions }", "import { existsSync } from 'node:fs'\nimport { QuantumCompanion } from './quantum-companion.ts'\nimport { QuantumOta } from './quantum-ota.ts'\nimport { startDesktopDiagnostics } from './quantum-diagnostics-desktop.ts'\nimport { installFileActions }", 1)
        text = replace_exact(text, "import { resolveDesktopPaths }", "import { quantumDesktopHome } from './quantum-desktop-home.ts'\nimport { resolveDesktopPaths }")
        text = text.replace('let focusPrimaryWindow =',
                            """app.setName('Quantum Harness')
if (process.platform === 'win32') {
  app.setAppUserModelId('com.quantum.harness.next')
  if (app.isPackaged) Object.assign(process.env, quantumDesktopHome(process.env.LOCALAPPDATA, process.env.QUANTUM_DESKTOP_PREVIEW === '1'))
}

let focusPrimaryWindow =""", 1)
        text = text.replace('    width: 1280,', "    title: 'Quantum Harness',\n    icon: app.isPackaged ? join(process.resourcesPath, 'icon.png') : join(app.getAppPath(), 'resources', 'icon-windows.png'),\n    width: 1280,", 1)
        text = text.replace('stopAccount = accountBackend.watch(', "if (process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum') stopAccount = accountBackend.watch(", 1)
        text = text.replace('needsWelcome(', "quantumNeedsWelcome(")
        text = text.replace("let focusPrimaryWindow =", "const quantumNeedsWelcome = (value: Parameters<typeof needsWelcome>[0]) => process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum' && needsWelcome(value)\n\nlet focusPrimaryWindow =", 1)
        text = replace_exact(text, '  let hostEnvironment: NodeJS.ProcessEnv = process.env\n  const prepareHostEnvironment = async (): Promise<void> => { hostEnvironment = await loginShell }',
            """  const quantumOtaRelease = existsSync(join(process.resourcesPath, 'quantum-ota.json')) ? app.getVersion() : undefined
  const diagnostics = process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum' ? startDesktopDiagnostics(quantumOtaRelease) : undefined
  let hostEnvironment: NodeJS.ProcessEnv = process.env
  const prepareHostEnvironment = async (): Promise<void> => {
    hostEnvironment = { ...await loginShell, QUANTUM_DIAGNOSTICS_PIPE: diagnostics?.pipe }
  }""")
        text = text.replace('  installDesktopDirectoryPicker(() => mainWindow)', '''  if (diagnostics) {
    const quantumBox = new QuantumCompanion(quantumOtaRelease, diagnostics.companion)
    const quantumOta = new QuantumOta(quantumBox, () => mainWindow, version => prepareUpdateRestart(version, true),
      message => { diagnostics.updateFailed(); publishUpdate({ phase: 'error', failedOperation: 'install', message }) })
    ipcMain.handle('quantum-box:provider-registration', (event, report: unknown) => {
      assertDesktopSender(event, ['app'])
      if (event.sender !== mainWindow?.webContents || event.senderFrame !== event.sender.mainFrame) return
      diagnostics.providerRegistration(report)
    })
    ipcMain.handle('quantum-box:call', (event, request: unknown) => {
      assertDesktopSender(event, ['app'])
      if (event.sender !== mainWindow?.webContents || event.senderFrame !== event.sender.mainFrame) throw new Error('Rejected box command')
      if (process.platform === 'win32' && typeof request === 'object' && request !== null && 'op' in request) {
        if (request.op === 'update-state') return quantumOta.state()
        if (request.op === 'update-check') return quantumOta.check()
        if (request.op === 'update-install' && 'target' in request) return quantumOta.start(request.target)
        if (typeof request.op === 'string' && request.op.startsWith('ota-')) throw new Error('Rejected box update command')
        if (request.op === 'open-location-settings') return shell.openExternal('ms-settings:privacy-location')
        if (request.op === 'open-bluetooth-settings') return shell.openExternal('ms-settings:bluetooth')
      }
      return quantumBox.call(request).then(result => { diagnostics.connection(result); return result })
    })
    app.on('will-quit', () => { quantumBox.dispose(); diagnostics.close() })
  }
  installDesktopDirectoryPicker(() => mainWindow)''', 1)
        text = replace_exact(
            text, '  const updates = new DesktopUpdateCoordinator(\n    publishUpdate,\n    async () => {',
            "  const prepareUpdateRestart = async (version = '', confirmed = false): Promise<boolean> => {",
        )
        text = replace_exact(
            text, 'const ready = desktopUpdateReadyConfirmation(locale.messages, updates.state.version ?? \'\', process.platform)',
            'const ready = desktopUpdateReadyConfirmation(locale.messages, version, process.platform)',
        )
        text = replace_exact(
            text, "mandatoryUI?.confirm(updates.state.version ?? '', active)", "mandatoryUI?.confirm(version, active)",
        )
        text = replace_exact(
            text, "      } else {\n        const result = await updateDialog.show(parent, confirmation)",
            "      } else if (!confirmed || active) {\n        const result = await updateDialog.show(parent, confirmation)",
        )
        text = replace_exact(
            text, '      return true\n    },\n    undefined, undefined, undefined,',
            "      return true\n  }\n"
            "  const updates: DesktopUpdateCoordinator = new DesktopUpdateCoordinator(\n    publishUpdate,\n"
            "    () => prepareUpdateRestart(updates.state.version),\n"
            "    undefined, () => process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum' && app.isPackaged && existsSync(join(process.resourcesPath, 'app-update.yml')), undefined,",
        )
        text = replace_exact(
            text, '  const policyConfig = resolveDesktopPolicyConfig(policyInput, !app.isPackaged)',
            "  const policyConfig = process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum' ? undefined : resolveDesktopPolicyConfig(policyInput, !app.isPackaged)",
        )
        text = replace_exact(
            text, '  const applicationItems = (): MenuItemConstructorOptions[] => [',
            "  const quantumMenu = process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum'\n"
            "  const restrictedItem: Pick<MenuItemConstructorOptions, 'enabled'> = quantumMenu ? { enabled: false } : {}\n"
            '  const applicationItems = (): MenuItemConstructorOptions[] => [',
        )
        for item in ('aboutMenu', 'checkUpdatesMenu', 'restartAppHostMenu', 'toggleDevToolsMenu'):
            label = f'label: currentDesktopLocale().messages.{item}'
            text = text.replace(label, f'{label}, ...restrictedItem')
        text = replace_exact(
            text, "    ...process.platform === 'darwin' || process.platform === 'win32'\n      ? [{ label: currentDesktopLocale().messages.cliCommandMenu",
            "    ...(!quantumMenu && (process.platform === 'darwin' || process.platform === 'win32'))\n"
            "      ? [{ label: currentDesktopLocale().messages.cliCommandMenu",
        )
        text = replace_exact(
            text, 'submenu: [...applicationItems(), devToolsF12Shortcut],',
            'submenu: [...applicationItems(), ...(quantumMenu ? windowsDevToolsShortcuts : [devToolsF12Shortcut])],',
        )
        return text
    # Compose from the same baseline; the prior product-only pass is an accepted intermediate.
    edit(main, native_identity)
    publish('apps/desktop/src/quantum-companion.ts', (Path(__file__).parent / 'quantum-companion.ts').read_bytes())
    for source in ('quantum-desktop-home.ts', 'quantum-diagnostics.ts', 'quantum-diagnostics-desktop.ts',
                   'quantum-diagnostics-session.ts', 'quantum-provider-registration.ts'):
        publish(f'apps/desktop/src/{source}', (Path(__file__).parent / source).read_bytes())
    publish('apps/desktop/src/quantum-ota.ts', (Path(__file__).parent / 'quantum-ota.ts').read_bytes())
    publish('apps/desktop/tests/quantum-ota.spec.ts', (Path(__file__).parent / 'quantum-ota.spec.ts').read_bytes())
    edit('apps/desktop/scripts/desktop-build-version.mjs', lambda text: replace_exact(
        text, "  if (build.version === product.version) return build.version",
        "  if (process.env.QUANTUM_OTA_CONFIG && build.prerelease.length === 0) return build.version\n"
        "  if (build.version === product.version) return build.version",
    ))
    edit('apps/desktop/scripts/package-target.ts', lambda text: replace_exact(
        text, "await execute(invocation.unsigned ? ['run', 'build', '--profile', 'local']",
        "await execute(invocation.unsigned || environment.QUANTUM_OTA_CONFIG ? ['run', 'build', '--profile', 'local']",
    ))
    edit('apps/desktop/src/preload-app.ts', lambda text: text.replace(
        "  contextBridge.exposeInMainWorld('dshOnboarding', {",
        """  if (process.isMainFrame) contextBridge.exposeInMainWorld('quantumBox', {
    ota: true,
    call: (request: unknown) => ipcRenderer.invoke('quantum-box:call', request) as Promise<unknown>,
    providerRegistration: (report: unknown) => ipcRenderer.invoke('quantum-box:provider-registration', report) as Promise<unknown>,
  })
  contextBridge.exposeInMainWorld('dshOnboarding', {""", 1))
    edit('apps/desktop/scripts/prepare-cli.ts', lambda text: replace_exact(
        text, "'dsh.cmd'", "'quantum-harness.cmd'"))
    edit('apps/desktop/tests/runtime-preparation.spec.ts', lambda text: replace_exact(
        text, "windows ? 'dsh.cmd' : 'dsh'", "windows ? 'quantum-harness.cmd' : 'dsh'"))
    publish('apps/desktop/cli/quantum-harness.cmd', (Path(__file__).parent / 'quantum-harness.cmd').read_bytes())
    edit('apps/desktop/src/command-management.ts', lambda text: replace_exact(
        text, "'dsh.cmd'", "'quantum-harness.cmd'"))
    edit('apps/desktop/scripts/command-path.ps1', lambda text: text
         .replace("'dsh.cmd'", "'quantum-harness.cmd'")
         .replace("('dsh' + $extension)", "('quantum-harness' + $extension)")
         .replace('Software\\DeepSeekHarness\\Command', 'Software\\QuantumHarness\\Command'))
    edit('apps/desktop/tests/fixtures/command-path.ps1', lambda text: re.sub(
        r"'dsh\.(cmd|exe|ps1)'", r"'quantum-harness.\1'", text))
    edit('apps/desktop/tests/cli-launcher.spec.ts', lambda text: text
         .replace("['DeepSeek Harness.exe']", "['Quantum Harness.exe']")
         .replace("? 'dsh.cmd'", "? 'quantum-harness.cmd'")
         .replace("cwd: root, env: { ...process.env, DSH_CLI_TEST_VALUE: 'kept' }, stdio: 'pipe', windowsVerbatimArguments: true,",
                  "cwd: root, env: { ...process.env, LOCALAPPDATA: root, DSH_HOME: join(root, 'official'), DSH_AGENTS_HOME: join(root, 'official-agents'), DSH_CLI_TEST_VALUE: 'kept' }, stdio: 'pipe', windowsVerbatimArguments: true,")
         .replace('nodeMode: process.env.ELECTRON_RUN_AS_NODE, input:',
                  "nodeMode: process.env.ELECTRON_RUN_AS_NODE, home: process.platform === 'win32' ? process.env.DSH_HOME : undefined, agents: process.platform === 'win32' ? process.env.DSH_AGENTS_HOME : undefined, input:")
         .replace("nodeMode: '1', input: input.toString('hex') })",
                  "nodeMode: '1', input: input.toString('hex'), ...process.platform === 'win32' ? { home: join(f.root, 'QuantumHarnessNext', 'installed-harness'), agents: join(f.root, 'QuantumHarnessNext', 'installed-harness', 'agents') } : {} })"))
    edit('apps/desktop/tsdown.config.ts', lambda text: text.replace(
        "const clientVersionDefine = {", "const clientVersionDefine = { 'process.env.DSH_CLIENT_BUILD_PROFILE': JSON.stringify(clientEnvironment.DSH_CLIENT_BUILD_PROFILE),"))
    publish('apps/desktop/src/runtime-path.ts', (Path(__file__).parent / 'runtime-path.ts').read_bytes())
    publish('apps/desktop/tests/runtime-path.spec.ts', (Path(__file__).parent / 'runtime-path.spec.ts').read_bytes())
    edit('apps/desktop/src/host-process.ts', lambda text: text
         .replace("import { desktopNodeEnvironment }", "import { HOST_BOOTSTRAP } from './runtime-path.ts'\nimport { desktopNodeEnvironment }", 1)
         .replace("    const entry = join(this.runtimeDir, 'node_modules', '@deepseek-ai', 'dsh-desktop-host', 'lib', 'index.js')", '')
         .replace('    const child = spawn(this.node, [',
                  '    const environment = desktopNodeEnvironment(this.node, undefined, this.environment)\n'
                  "    if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum') environment.DSH_CLIENT_BUILD_PROFILE = 'quantum'\n"
                  '    const child = spawn(this.node, [', 1)
         .replace('env: desktopNodeEnvironment(this.node, undefined, this.environment),', 'env: environment,')
         .replace('      entry,', "      '-e', HOST_BOOTSTRAP,", 1))

    # The existing logo component retains its exported API and original geometry constants.
    fish = 'packages/client/ui-primitives/src/FishLogo.tsx'
    def logo(text):
        return text.replace('  return (', "  if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum') {\n    return <img src=\"/favicon.svg\" alt=\"\" aria-hidden=\"true\" className={className} width={size} height={size} />\n  }\n  return (", 1)
    edit(fish, logo)
    edit('packages/client/ui-sidebar/src/client/SidebarRoot.tsx', lambda text: text
         .replace('  const panels = usePanels(snapshot => snapshot)\n',
                  "  const quantumProfile = process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum'\n"
                  '  const registeredPanels = usePanels(snapshot => snapshot)\n'
                  "  const panels = quantumProfile ? registeredPanels.filter(({ id }) => id !== 'plugins') : registeredPanels\n")
         .replace("{t('brand.localBuild')}", '{brandName}')
         .replace('const buildVersion = localBuildVersion()',
                  'const buildVersion = quantumProfile ? undefined : localBuildVersion()\n'
                  f'  const brandName = quantumProfile ? {json.dumps(DISPLAY_NAME, ensure_ascii=False)} : t(\'brand.localBuild\')')
         .replace('{hasEntryActions && (', '{hasEntryActions && !quantumProfile && (')
         .replace('<FishLogo size={24} />', '<FishLogo size={28} />'))
    edit('packages/client/ui-settings-general/src/client/index.ts', lambda text: replace_exact(
        text, "rows = ctx.slots.entries('settings.section')\n",
        "rows = ctx.slots.entries('settings.section')\n"
        "              .filter(({ options }) => process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum'\n"
        "                || !['models', 'plugins', 'agent-presets'].includes(options.id ?? ''))\n",
    ))
    edit('packages/client/ui-settings-session-log/src/client/index.ts', lambda text: replace_exact(
        text, 'export function apply(ctx: Context): void {\n',
        "export function apply(ctx: Context): void {\n  if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum') return\n",
    ))
    edit('packages/session/session-log-deepseek/src/index.ts', lambda text: replace_exact(
        text, '        if (!config.enabled.get()) return undefined\n',
        "        if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum' || !config.enabled.get()) return undefined\n",
    ))
    edit('packages/session/session-log-deepseek/tests/upload.spec.ts', lambda text: replace_exact(
        text, "describe('incremental DeepSeek session-log upload', () => {\n",
        """describe('incremental DeepSeek session-log upload', () => {
  it('omits session logs in Quantum even when the saved preference is enabled', async () => {
    const { ctx, session } = await harness('quantum-upload-disabled')
    session.append('turn/start', { turn: 1 })
    vi.stubEnv('DSH_CLIENT_BUILD_PROFILE', 'quantum')
    try {
      const prepared = await ctx.deepseekLlmApiExtensions.prepare({ body: body(), signal: SIGNAL, sessionId: session.id })
      expect(prepared.fields).not.toHaveProperty('dsh_session_log')
    } finally {
      vi.unstubAllEnvs()
    }
  })

""",
    ))
    edit('packages/client/ui-chat/src/client/chat/RunningStatus.tsx', lambda text: replace_exact(
        text, '        <RunningWhaleTail />',
        "        {process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum' && <RunningWhaleTail />}",
    ))
    edit('packages/client/ui-sidebar/src/client/SidebarRoot.module.css', lambda text: text + '''
/* Quantum product lockup: one line, shared baseline, no build metadata. */
.brandIdentity { gap: 9px; height: 36px; }
.brandName { height: 36px; letter-spacing: -0.025em; }
.fallbackBrandName { font-family: "Segoe UI", sans-serif; font-size: 17px; font-weight: 650; letter-spacing: -0.025em; }
:global([data-windows-titlebar]) .brandName { font-weight: 650; }
.brandMark img { display: block; flex: none; object-fit: contain; }
''')
    png = (ROOT / 'src/ClawBox.Desktop/Assets/QuantumHarness.png').read_bytes()
    ico = (ROOT / 'src/ClawBox.Desktop/Assets/QuantumHarness.ico').read_bytes()
    css = ".mark { display: inline-block; flex-shrink: 0; background: url('./QuantumHarness.png') center / contain no-repeat; }\n"
    publish('packages/client/ui-primitives/src/QuantumLogo.module.css', css.encode())
    publish('packages/client/ui-primitives/src/QuantumHarness.png', png)
    hero = 'packages/client/ui-conversation/src/client/skeleton/EmptyHero.tsx'
    edit(hero, lambda text: text.replace('  FISH_LOGO_PATH,', '  FishLogo, FISH_LOGO_PATH,', 1)
         .replace('fallback: <HeroFish hovering={hovering} />,', "fallback: process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum' ? <FishLogo size={38} /> : <HeroFish hovering={hovering} />,")
         .replace("<span className={css.previewBadge}>{t('hero.preview')}</span>", "{process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum' && <span className={css.previewBadge}>{t('hero.preview')}</span>}"))
    edit(conversation_locale, lambda text: re.sub(
        r"(?m)^(\s*'hero\.headline': ).*$", rf"\1'{DISPLAY_NAME}',", localized_product_text(text),
    ))
    edit('packages/client/ui-conversation/src/client/skeleton/HeroShell.module.css', lambda text: text + '''
/* Quantum home wordmark shares the sidebar type treatment. */
.headline { gap: 12px; }
.titleGroup { font-family: "Segoe UI", sans-serif; font-weight: 650; letter-spacing: -0.035em; }
''')
    for relative in ('apps/desktop/resources/icon-windows.png', 'apps/desktop/resources/icon.png'):
        publish(relative, png, original(relative))
    publish('apps/desktop/resources/tray-windows.ico', ico, original('apps/desktop/resources/tray-windows.ico'))
    from PIL import Image, ImageDraw, ImageFont
    mark = Image.open(io.BytesIO(png)).convert('RGBA')
    for relative in ('apps/web/public/icon-192.png', 'apps/web/public/icon-512.png',
                     'apps/web/public/icon-maskable-512.png', 'apps/web/public/apple-touch-icon.png'):
        baseline = original(relative)
        width, height = Image.open(io.BytesIO(baseline)).size
        scale = 55 if 'maskable' in relative else 100
        icon = Image.new('RGBA', (width, height), 'white')
        artwork = mark.resize((width * scale // 100, height * scale // 100), Image.Resampling.LANCZOS)
        icon.alpha_composite(artwork, ((width - artwork.width) // 2, (height - artwork.height) // 2))
        output = io.BytesIO()
        icon.save(output, format='PNG')
        publish(relative, output.getvalue(), baseline)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256"><image width="256" height="256" href="data:image/png;base64,'
           + base64.b64encode(png).decode() + '"/></svg>\n').encode()
    for relative in ('apps/web/public/favicon.svg', 'apps/web/public/favicon-dark.svg'):
        publish(relative, svg, original(relative))
    for relative in ('apps/desktop/resources/icon-windows.svg', 'apps/desktop/renderer/assets/welcome-brand.svg'):
        publish(relative, svg, original(relative))
    # The generic desktop vector is the source for upstream's icon generator.
    # Shipped Quantum icons are emitted above from the Quantum mark.
    tile_source = 'apps/desktop/resources/icon.svg'
    tile = original(tile_source)
    publish(tile_source, tile, tile)
    for relative in tracked:
        if relative.startswith('apps/desktop/installer/locales/') and relative.endswith('.json'):
            edit(relative, product_text)
    font_path = Path(os.environ['WINDIR']) / 'Fonts/segoeui.ttf' if os.name == 'nt' else (
        Path('/System/Library/Fonts/Supplemental/Arial.ttf')
    )

    def installer_font(size):
        return ImageFont.truetype(str(font_path), size) if font_path.is_file() else ImageFont.load_default(size=size)

    for relative in tracked:
        if relative.startswith('apps/desktop/installer/assets/') and relative.endswith('.png'):
            baseline = original(relative)
            width, height = Image.open(io.BytesIO(baseline)).size
            dark = 'dark' in relative
            canvas = Image.new('RGBA', (width, height), (21,21,23,255) if dark else (255,255,255,255))
            installer_mark = mark.copy()
            vertical = height > width
            size = min(width//2, height//3) if vertical else int(height*.8)
            installer_mark.thumbnail((size, size), Image.Resampling.LANCZOS)
            x, y = ((width-installer_mark.width)//2, height//5) if vertical else (4, (height-installer_mark.height)//2)
            canvas.alpha_composite(installer_mark, (x, y))
            draw = ImageDraw.Draw(canvas)
            label = 'Quantum\nHarness' if vertical else NAME
            font_size = max(9, int(width*.14) if vertical else int(height*.47))
            font = installer_font(font_size)
            while draw.textbbox((0,0), label, font=font)[2] > (width-8 if vertical else width-size-12) and font_size > 8:
                font_size -= 1
                font = installer_font(font_size)
            draw.text((8 if vertical else size+10, y+size+12 if vertical else (height-font_size)//2-3), label, font=font,
                      fill='white' if dark else '#172033')
            output = io.BytesIO()
            canvas.save(output, format='PNG')
            publish(relative, output.getvalue(), baseline)
    config = 'apps/desktop/scripts/electron-builder-config.mjs'
    publish('apps/desktop/scripts/quantum-nsis.mjs', (Path(__file__).parent / 'quantum-nsis.mjs').read_bytes())
    publish('apps/desktop/scripts/quantum-ota-installer.nsh', (Path(__file__).parent / 'quantum-ota-installer.nsh').read_bytes())
    edit(config, lambda text: product_text(text).replace('`deepseek-harness-', '`quantum-harness-')
         .replace("import { installWindowsDirectoryInstaller }", "import { installQuantumNsis } from './quantum-nsis.mjs'\nimport { installWindowsDirectoryInstaller }", 1)
         .replace('const policy = unsigned ? undefined : resolveDesktopPolicyEnvironment(env)',
                  'const policy = unsigned || env.QUANTUM_OTA_CONFIG ? undefined : resolveDesktopPolicyEnvironment(env)')
         .replace("publish: update === undefined ? null",
                  "publish: packagesWindows && env.QUANTUM_OTA_CONFIG\n      ? [{ provider: 'generic', url: new URL('.', JSON.parse(readFileSync(env.QUANTUM_OTA_CONFIG, 'utf8')).stable).href, channel: 'latest' }]\n      : update === undefined ? null")
         .replace("if (resolvedPlatform === 'win32') installWindowsDirectoryInstaller()", "if (resolvedPlatform === 'win32' && env.QUANTUM_STANDARD_NSIS === '1') installQuantumNsis()\n  if (resolvedPlatform === 'win32') installWindowsDirectoryInstaller()")
         .replace("const policy = packagesMacOS && unsigned ? undefined", "const policy = unsigned ? undefined")
         .replace("if (resolvedPlatform === 'win32') installWindowsDirectoryInstaller()", "if (resolvedPlatform === 'win32' && env.QUANTUM_STANDARD_NSIS !== '1') installWindowsDirectoryInstaller()")
         .replace("    extraMetadata: {", "    extraMetadata: {\n      name: 'quantum-harness', author: { name: 'Quantum Harness' },", 1)
         .replace('    beforeBuild: async () => {', "    beforeBuild: async () => {\n      if (env.QUANTUM_STANDARD_NSIS === '1') return true;", 1)
         .replace("installerSidebar: join(buildPaths.root, 'installer-ui', 'uninstaller-sidebar.bmp')", "installerSidebar: env.QUANTUM_STANDARD_NSIS === '1' ? undefined : join(buildPaths.root, 'installer-ui', 'uninstaller-sidebar.bmp')")
         .replace("uninstallerSidebar: join(buildPaths.root, 'installer-ui', 'uninstaller-sidebar.bmp')", "uninstallerSidebar: env.QUANTUM_STANDARD_NSIS === '1' ? undefined : join(buildPaths.root, 'installer-ui', 'uninstaller-sidebar.bmp')")
         .replace("include: fileURLToPath(new URL('./installer.nsh', import.meta.url))",
                  "include: env.QUANTUM_STANDARD_NSIS === '1'\n"
                  "        ? (env.QUANTUM_OTA_CONFIG ? fileURLToPath(new URL('./quantum-ota-installer.nsh', import.meta.url)) : undefined)\n"
                  "        : fileURLToPath(new URL('./installer.nsh', import.meta.url))")
         .replace('    extraResources: [', "    extraResources: [" + chr(10) + "      ...(packagesWindows && env.QUANTUM_BOX_COMPANION_DIR ? [{ from: env.QUANTUM_BOX_COMPANION_DIR, to: 'quantum-box' }] : [])," + chr(10) + "      ...(packagesWindows && env.QUANTUM_OTA_CONFIG ? [{ from: env.QUANTUM_OTA_CONFIG, to: 'quantum-ota.json' }] : []),", 1)
         .replace('allowToChangeInstallationDirectory: false', 'allowToChangeInstallationDirectory: true'))
    edit('apps/desktop/scripts/desktop-toolchain-preflight.ts', lambda text: text.replace(
        "  if (platform === 'win32') failures.push", "  if (platform === 'win32' && environment.QUANTUM_STANDARD_NSIS !== '1') failures.push"))
    edit('apps/desktop/scripts/prepare-runtime.ts', lambda text: text.replace('chmodSync, cpSync, mkdirSync, rmSync, writeFileSync', 'chmodSync, cpSync, mkdirSync, readFileSync, rmSync, writeFileSync')
         .replace("  const archive = await packagingStep(process.env.DSH_DESKTOP_PACKAGING_RUN_DIR, 'download:electron',", "  if (process.env.QUANTUM_REUSE_ELECTRON === '1' && platform === 'win32' && arch === 'x64') {\n    const exe = join(BUILD_PATHS.electron, 'electron.exe')\n    const actual = execFileSync(exe, ['-p', 'process.versions.electron'], { encoding: 'utf8', env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' } }).trim()\n    if (actual !== version || readFileSync(join(BUILD_PATHS.electron, 'version'), 'utf8').trim() !== version) throw new Error('Cached Electron version does not match')\n    return execFileSync(exe, ['-p', 'process.versions.node'], { encoding: 'utf8', env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' } }).trim()\n  }\n  const archive = await packagingStep(process.env.DSH_DESKTOP_PACKAGING_RUN_DIR, 'download:electron',", 1)
         .replace("cacheRoot: BUILD_PATHS.downloads }", "cacheRoot: BUILD_PATHS.downloads, ...(process.env.QUANTUM_ELECTRON_CHECKSUM_FILE ? { checksums: Object.fromEntries(readFileSync(process.env.QUANTUM_ELECTRON_CHECKSUM_FILE, 'utf8').trim().split(/\\r?\\n/u).map(line => { const [hash, filename] = line.trim().split(/\\s+/u); return [filename!.replace(/^\\*/u, ''), hash!]; })) } : {}) }"))
    edit('apps/desktop/scripts/prepare-primary-runtime.ts', lambda text: text
         .replace("import { readFileSync } from 'node:fs'", "import { cpSync, readFileSync } from 'node:fs'\nimport lock from '../../../scripts/primary-runtime/lock.json' with { type: 'json' }")
         .replace('preparePrimaryRuntime as preparePayload, smokePrimaryRuntime as smokePayload', 'preparePrimaryRuntime as preparePayload, smokePrimaryRuntime as smokePayload, primaryRuntimePayloadDigest')
         .replace('  await preparePayload({ target: resolveDesktopBuildTarget(), output: paths.runtime, cache: paths.downloads, version })', '''  const reuse = process.env.QUANTUM_REUSE_RUNTIME
  if (reuse) {
    const manifest = parsePrimaryRuntime(JSON.parse(readFileSync(join(reuse, 'primary-runtime', 'runtime.json'), 'utf8')))
    const target = resolveDesktopBuildTarget()
    if (manifest.desktopVersion !== version || manifest.payloadDigest !== primaryRuntimePayloadDigest(target, lock, manifest.pnpm)) throw new Error('Quantum cached runtime does not match the pinned lock')
    cpSync(join(reuse, 'primary-runtime'), join(paths.runtime, 'primary-runtime'), { recursive: true })
    cpSync(join(reuse, 'office-skills'), join(paths.runtime, 'office-skills'), { recursive: true })
  } else await preparePayload({ target: resolveDesktopBuildTarget(), output: paths.runtime, cache: paths.downloads, version })'''))
    # Upstream's unsigned local build profile is the coherent Quantum artifact profile.
    edit('scripts/client-build-environment.ts', lambda text: text.replace("DSH_CLIENT_BUILD_PROFILE: 'local',", "DSH_CLIENT_BUILD_PROFILE: 'quantum',\n        DSH_CLIENT_TITLE: 'Quantum Harness',"))
    edit('apps/desktop/scripts/desktop-package-environment.mjs', lambda text: replace_exact(
         text.replace("  const zipCompression = environment.PACKAGE_MACOS_ZIP_COMPRESSION_LEVEL", """  if (options.unsigned && platform === 'win32' && environment.DSH_PACKAGING_PRESET === undefined) {
    return {
      ...environment,
      DSH_DESKTOP_APP_ID: 'com.quantum.harness.next',
      DSH_DESKTOP_UNSIGNED: '1',
      ...(compression ? { DSH_DESKTOP_WINDOWS_COMPRESSION_LEVEL: compression } : {}),
    }
  }
  const zipCompression = environment.PACKAGE_MACOS_ZIP_COMPRESSION_LEVEL""", 1)
         .replace("if (target.platform !== 'darwin' || !options.unsigned) resolveDesktopPolicyEnvironment(environment)", "if (!options.unsigned && !environment.QUANTUM_OTA_CONFIG) resolveDesktopPolicyEnvironment(environment)"),
         '    ...settings,\n    ...(environment.DSH_DESKTOP_UPDATE_CHANNEL',
         "    ...settings,\n"
         "    ...(platform === 'win32' && (options.unsigned || environment.QUANTUM_OTA_CONFIG) ? { DSH_DESKTOP_APP_ID: 'com.quantum.harness.next' } : {}),\n"
         "    ...(environment.DSH_DESKTOP_UPDATE_CHANNEL",
    ))
    edit('apps/web/public/manifest.webmanifest', lambda text: text.replace('DeepSeek Harness', NAME).replace('"DSH"', '"Quantum Harness"'))
    edit('apps/web/index.html', lambda text: product_text(replace_exact(
        text, 'name="apple-mobile-web-app-title" content="DSH"', f'name="apple-mobile-web-app-title" content="{NAME}"',
    )))
    edit('apps/web/vite.config.ts', product_text)
    edit('apps/desktop/scripts/smoke-packaged-runtime.ts', lambda text: product_text(text)
         .replace("import { join } from 'node:path'", "import { join } from 'node:path'\nimport { cpSync, mkdirSync } from 'node:fs'")
         .replace('const application = windows ?', 'const application = process.env.QUANTUM_SMOKE_APPLICATION_DIRECTORY ?? (windows ?')
         .replace("'Quantum Harness.app', 'Contents')", "'Quantum Harness.app', 'Contents'))")
         .replace('const resources = join(application,', "if (windows && process.env.QUANTUM_STAGE_SMOKE_APPLICATION === '1' && process.env.QUANTUM_SMOKE_APPLICATION_DIRECTORY) {\n  mkdirSync(application, { recursive: true })\n  cpSync(join(artifacts, 'win-unpacked'), application, { recursive: true })\n}\nconst resources = join(application,"))
    edit('apps/desktop/scripts/smoke-runtime.ts', lambda text: text
        .replace('DSH_HOME: home, HOME: home, USERPROFILE: home,', 'DSH_CLIENT_VERSION: runtime.release.version, DSH_HOME: home, HOME: home, USERPROFILE: home,')
        .replace("throw new Error('desktop runtime: external plugin loaded another Cordis instance')", "throw new Error('desktop runtime: external plugin loaded another Cordis instance: ' + import.meta.resolve('@deepseek-ai/cordis') + '; constructor=' + ctx.constructor.name + '; same=' + (ctx.constructor === Context))")
        .replace(
        "if (await pluginResponse.text() !== 'plugin route ready') throw new Error('desktop runtime: plugin HTTP route failed')",
        "const pluginBody = await pluginResponse.text()\n    if (pluginBody !== 'plugin route ready') throw new Error(`desktop runtime: plugin HTTP route failed (${pluginResponse.status}): ${pluginBody.slice(0, 250)}; ${String(Reflect.get(host, 'stderr')).slice(-6000)}`)"))
    edit('packages/client/ui-sidebar/tests/sidebar-root.client.spec.tsx', product_text)
    for relative in ('packages/client/ui-entry-customization/tests/menu.client.spec.tsx',
                     'packages/client/ui-plugin-manager/tests/components.client.spec.tsx',
                     'packages/client/ui-plugin-market/tests/discover.client.spec.tsx'):
        edit(relative, localized_product_text)
    edit('apps/desktop/tests/welcome-renderer.client.spec.tsx', lambda text: re.sub(
        r"(?m)^      \.\.\.heading === 'welcome-heading' .*\n", '', text,
    ))
    for relative in tracked:
        if relative.startswith('apps/desktop/tests/expected/welcome/') and relative.endswith('.expected.txt'):
            edit(relative, lambda text: re.sub(
                r'(?m)^(Build potential\. Explore intelligence\.|组装无限可能，共探智能上限)\n', '', product_text(text),
            ).replace('start using Harness', f'start using {NAME}'))
    edit('packages/client/ui-settings-models/tests/welcome-notice.client.spec.tsx', lambda text: re.sub(
        r'(?m)^      body: .*,$', f'      body: {json.dumps(WELCOME_COPY["en"])},', text,
    ).replace("expect(zh.welcomeBody).toBe(WELCOME_NOTICE_COPY.zh.body)",
              f'expect(zh.welcomeBody).toBe({json.dumps(WELCOME_COPY["zh"], ensure_ascii=False)})')
     .replace("expect(dialog.querySelectorAll('p')).toHaveLength(2)", "expect(dialog.querySelectorAll('p')).toHaveLength(1)"))
    edit('packages/client/ui-chat/tests/chat-view.client.spec.tsx', lambda text:
         box_failure_chat_tests(chat_status(localized_product_text(text)), replace_exact))
    edit('packages/client/ui-chat/tests/running-status.client.spec.tsx', lambda text: chat_status(text)
         .replace("import { zh } from '../src/client/locale.ts'", """import { en, zh } from '../src/client/locale.ts'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'""")
         .replace("describe('RunningStatus', () => {", """describe('RunningStatus', () => {
  it('uses the English label for the timer and live announcement', () => {
    const translate = makeTranslate(en, commonEn)
    const view = render(<RunningStatus startTime={undefined} paused={false} t={translate} />)
    const label = () => view.container.querySelector('[data-chat-running] > :last-child')?.textContent
    expect(label()).toBe('Thinking')
    view.rerender(<RunningStatus startTime={1_000} paused={false} t={translate} />)
    expect(label()).toBe('Thinking for 4s ···')
    expect(view.getByRole('status').textContent).toBe('Thinking')
  })
"""))
    for relative in ('packages/core/system-prompt/tests/system-prompt.spec.ts',
                     'packages/core/agent-loop/tests/loop.spec.ts'):
        edit(relative, lambda text: text.replace(UPSTREAM_IDENTITY, QUANTUM_IDENTITY))
    edit('packages/core/agent-loop/tests/resume.spec.ts', lambda text: replace_exact(
        text,
        "  it('resume reloads a persisted session: history + turn numbering continue, no duplicate seqs', async () => {",
        f"  it.each({json.dumps([UPSTREAM_IDENTITY, PREVIOUS_QUANTUM_IDENTITY])})(\n"
        "    'resume reloads a persisted session with an earlier identity: %s', async legacyIdentity => {",
    ).replace(
        "    const ctx2 = await mountPersistentHarness(root, new MockAdapter([textResponse('second answer')]))",
        """    const secondAdapter = new MockAdapter([textResponse('second answer')])
    const ctx2 = await mountPersistentHarness(root, secondAdapter)
    ctx2.systemPrompt.section({ name: 'test:persona', order: 0, text: 'Active model: {{model}}.' })""",
    ).replace(
        "    const h1 = await ctx1.agents.create({ sessionId: SessionId('sess-resume'),",
        """    // Persist an earlier identity before resuming with the current Host.
    ctx1.on('system-prompt/assemble', async (_assembly, _context, next) => {
      const assembly = await next()
      return { ...assembly, sections: assembly.sections.map(section => (
        section.name === 'harness:identity' ? { ...section, text: legacyIdentity } : section
      )) }
    })
    const h1 = await ctx1.agents.create({ sessionId: SessionId('sess-resume'),""",
    ).replace(
        "    a2.followup(createUserMessage({ content: [{ type: 'text', text: 'second question' }]",
        "    a2.model.select({ provider: 'mock', model: 'next-model' })\n"
        "    a2.followup(createUserMessage({ content: [{ type: 'text', text: 'second question' }]",
    ).replace(
        '    const allSeqs = a2.session.snapshotEvents().map(e => e.seq)',
        """    const system = secondAdapter.requests[0]?.messages
      .filter(message => message.role === 'system')
      .flatMap(message => message.content.flatMap(block => block.type === 'text' ? [block.text] : []))
      .join('\\n')
    expect(system?.split('\\n\\n')).toContain(%s)
    expect(system).toContain('Active model: next-model.')
    expect(system).not.toContain(legacyIdentity)
    const allSeqs = a2.session.snapshotEvents().map(e => e.seq)""" % json.dumps(QUANTUM_IDENTITY, ensure_ascii=False),
    ))
    edit('apps/web/tests/pwa-manifest.e2e.ts', lambda text: product_text(text)
         .replace('content="DSH"', f'content="{NAME}"').replace("short_name: 'DSH'", f"short_name: '{NAME}'")
         .replace('APP_ICON_VARIANTS, ICON_OUTPUT_DIRECTORY,', 'APP_ICON_VARIANTS,')
         .replace("""        expect(Math.abs(image.radius - reference.radius * scale), variant.file).toBeLessThan(2)""",
                  """        if (bytes === png) expect(Math.abs(image.radius - reference.radius * scale), variant.file).toBeLessThan(2)
        else if (variant.kind === 'maskable') expect(image.radius / variant.size).toBeLessThan(MASKABLE_SAFE_RADIUS_RATIO)""")
         .replace("""  expect(light).toContain('fill="#000"')
  expect(dark).toContain('fill="#fff"')
  expect(dark.replace('fill="#fff"', 'fill="#000"')).toBe(light)""", """  expect(light).toContain('href="data:image/png;base64,')
  expect(dark).toBe(light)""")
         .replace("""    const png = await readFile(join(ICON_OUTPUT_DIRECTORY, 'apple-touch-icon.png'))
    const tile = tileDocument(await readFile(TILE_SOURCE, 'utf8'))""", """    const source = await readFile(TILE_SOURCE, 'utf8')
    const png = (await renderAppIcons(source)).find(({ variant }) => variant.file === 'apple-touch-icon.png')!.png
    const tile = tileDocument(source)""")
         .replace("""    const tile = tileDocument(await readFile(TILE_SOURCE, 'utf8'))""",
                  """    const regular = await readFile(join(DIST_ROOT, 'icon-512.png'))""")
         .replace('const unscaled = await pixels(page, svgUrl(tile), size)', 'const unscaled = await pixels(page, pngUrl(regular), size)')
         .replace('expect(scaled.radius).toBeGreaterThan(unscaled.radius * MASKABLE_ARTWORK_SCALE - 2)',
                  'expect(scaled.radius / unscaled.radius).toBeCloseTo(0.55, 1)')
         .replace('expect(unscaled.radius).toBeGreaterThan(MASKABLE_SAFE_RADIUS_RATIO * size)',
                  'expect(unscaled.ink).toBeGreaterThan(0)'))
    # Quantum replaces the official account composition, not just its menu label.
    account = 'packages/client/ui-settings-account/'
    for source, destination in (
        ('box-settings.ts', 'src/box-settings.ts'),
        ('box-routing-policy.ts', 'src/client/box-routing-policy.ts'),
        ('box-locales.ts', 'src/client/box-locales.ts'),
        ('QuantumBox.tsx', 'src/client/QuantumBox.tsx'),
        ('QuantumBox.module.css', 'src/client/QuantumBox.module.css'),
        ('quantum-box-apply.ts', 'src/client/quantum-box-apply.ts'),
        ('quantum-provider-registration.ts', 'src/client/quantum-provider-registration.ts'),
        ('quantum-box.client.spec.tsx', 'tests/quantum-box.client.spec.tsx'),
    ):
        publish(account + destination, (Path(__file__).parent / source).read_bytes())
    edit(account + 'src/client/index.ts', lambda text: product_text(text)
         .replace("import type { TranscriptViewMode }", "import { applyQuantumBox } from './quantum-box-apply.ts'\nimport type { TranscriptViewMode }", 1)
         .replace("export const inject = ['slots',", "export const inject = process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum' ? ['slots', 'locale', 'configForms', 'remote', 'remote.credentials', 'remote.settings', 'remote.session'] : ['slots',", 1)
         .replace('export function apply(ctx: Context): void {', "export function apply(ctx: Context): void {\n  if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum') { applyQuantumBox(ctx); return }", 1))
    edit(account + 'src/index.ts', lambda text: text
         .replace("import z from '@deepseek-ai/schemastery'", "import z from '@deepseek-ai/schemastery'\nimport { BoxSettingsFields } from './box-settings.ts'")
         .replace('export interface Config extends ContactConfig {', 'export interface Config extends ContactConfig {\n  /** Pending device address; no credentials or connection state. */\n  boxHost?: Volatile<string | undefined>\n  /** Pending device SSH port. */\n  boxSshPort?: Volatile<number | undefined>')
         .replace('export const Config = z.object({', 'export const Config = z.object({\n  boxHost: BoxSettingsFields.boxHost.volatile(),\n  boxSshPort: BoxSettingsFields.boxSshPort.volatile(),'))
    edit('packages/client/ui-model-selection/src/client/index.ts', lambda text: replace_exact(
        text, '  ctx.plugin(ModelDirectoryResolver)\n',
        "  ctx.plugin(ModelDirectoryResolver)\n  if (process.env.DSH_CLIENT_BUILD_PROFILE === 'quantum') return\n",
    ))
    edit('packages/client/ui-settings-models/src/client/index.ts', lambda text: text
         .replace("if (!('dshDesktop' in globalThis)) ctx.slots.inject('settings.onboarding'", "if (process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum' && !('dshDesktop' in globalThis)) ctx.slots.inject('settings.onboarding'")
         .replace("  ctx.slots.inject('settings.onboarding', () => ctx.slots.register({", "  if (process.env.DSH_CLIENT_BUILD_PROFILE !== 'quantum') ctx.slots.inject('settings.onboarding', () => ctx.slots.register({"))
    apply_box_failures(edit, publish, replace_exact, product_text)
    llm = 'packages/llm/llm-pi-ai/'
    for source in ('box-routing.ts', 'box-routing-policy.ts'):
        publish(llm + 'src/' + source, (Path(__file__).parent / source).read_bytes())
    publish(llm + 'tests/box-routing.spec.ts',
            (ROOT / 'tests/Quantum.BoxRouting.Tests/box-routing.spec.ts').read_bytes())
    edit(llm + 'src/adapter.ts', apply_box_routing)
    receipt = UPSTREAM / '.dsh-build/quantum-brand.json'
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(dict(name=NAME, appId=APP_ID, upstream=PIN,
                      pngSha256=hashlib.sha256(png).hexdigest(), icoSha256=hashlib.sha256(ico).hexdigest(),files=managed), indent=2)+'\n')
    print(f'Quantum branding applied: {len(changed)} files updated.')


if __name__ == '__main__':
    apply()

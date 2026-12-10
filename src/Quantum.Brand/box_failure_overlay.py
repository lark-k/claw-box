"""Apply Quantum Box error presentation and carry the failed request's model source."""

import json
from pathlib import Path
import re


BOX_FAILURE_COPY = {
    'transport': (
        '暂时无法连接盒子的 AI 服务。请检查盒子电源和网络，恢复连接后重试。',
        'Cannot connect to the box’s AI service. Check the box’s power and network, then try again after it reconnects.',
    ),
    'timeout': (
        '盒子的 AI 服务响应超时，请稍后重试。',
        'The box’s AI service took too long to respond. Please try again shortly.',
    ),
    'streamClosed': (
        '盒子的 AI 回复在完成前中断，请重试。',
        'The box’s AI response ended before it completed. Try again.',
    ),
    'unavailable': (
        '盒子的 AI 模型暂不可用，请检查盒子连接后重试。',
        'The box’s AI model is temporarily unavailable. Check the box connection and try again.',
    ),
}


def box_failure_locale(text):
    def add_messages(match):
        language_index = 0 if match[1] == 'zh' else 1
        return match[0] + ''.join(
            f"  'boxFailure.{key}': {json.dumps(copy[language_index], ensure_ascii=False)},\n"
            for key, copy in BOX_FAILURE_COPY.items()
        )

    return re.sub(r'^export const (zh|en|ja|es|fr|de|ru|pt)\b[^{\n]*\{\n', add_messages, text, flags=re.M)


def apply_box_failures(edit, publish, replace_exact, product_text):
    chat = 'packages/client/ui-chat/src/client/'
    trajectory = 'packages/client/ui-trajectory/src/client/'
    contract = 'packages/client/ui-conversation/src/client/contract/'

    def patch(path, *replacements):
        def transform(text):
            text = product_text(text)
            for old, new in replacements:
                text = replace_exact(text, old, new)
            return text
        edit(path, transform)

    helper = Path(__file__).with_name('box-model-failure.ts').read_bytes()
    for path in (chat, trajectory):
        publish(path + 'box-model-failure.ts', helper)
    edit(trajectory + 'locales.ts', lambda text: box_failure_locale(product_text(text)))

    # Keep retries and the original failure unchanged. Record the step's
    # selected route beside the terminal failure for historical presentation.
    patch('packages/core/agent-loop/src/agent.ts',
          ('    let turnEnds: TurnEndReason | null = null\n',
           '    let turnEnds: TurnEndReason | null = null\n    let failureProvider: string | undefined\n'),
          ('            throw error\n          } finally {\n            stopRecovery()',
           "            if (error instanceof LlmError && decision.selection.provider === 'quantum-box-device') {\n"
           '              failureProvider = decision.selection.provider\n'
           '            }\n'
           '            throw error\n          } finally {\n            stopRecovery()'),
          ("        kind: 'error',\n        error: error instanceof LlmError",
           "        kind: 'error',\n"
           '        ...(error instanceof LlmError && failureProvider !== undefined ? { provider: failureProvider } : {}),\n'
           '        error: error instanceof LlmError'))
    patch('packages/core/session/src/types.ts',
          ("  error: { kind: 'error'; error: LlmFailure }",
           "  error: { kind: 'error'; error: LlmFailure; provider?: string }"))

    patch('packages/session/session-format-v2-to-v3/tests/canonical-envelopes.spec.ts',
          ("describe('canonical V2 to V3 envelopes', () => {\n",
           '''describe('canonical V2 to V3 envelopes', () => {
  it.each([undefined, 'quantum-box-device'])('restores a turn failure with model route %s', provider => {
    const failed = event('turn/end', 3, {
      turn: 1,
      reason: {
        kind: 'error',
        error: { code: 'TRANSPORT', message: 'fetch failed' },
        ...(provider === undefined ? {} : { provider }),
      },
    })
    const snapshot = artifact([...opening(), event('step/end', 2, { turn: 1, step: 1 }), failed])
    expect(restore(snapshot).events.at(-1)).toEqual(failed)
    expect(() => releasedV3SessionFormatCodec.encodeEvent(failed)).not.toThrow()
  })

'''))

    patch(contract + 'records.ts',
          ('  /** Sanitized provider message; empty when a known code owns localized copy. */',
           '  /** Model route for this failed request, when recorded. */\n  provider?: string\n'
           '  /** Sanitized provider message; empty when a known code owns localized copy. */'))
    patch(chat + 'conversation-nodes/turn-error.ts',
          ('    readonly code?: string\n', '    readonly code?: string\n    readonly provider?: string\n'),
          ('  const failure = endFailure(match.event.data.reason)\n',
           "  const reason = match.event.data.reason\n  const failure = endFailure(reason)\n"
           "  const provider = reason.kind === 'error' ? reason.provider : undefined\n"),
          ('    message: display.message,\n',
           '    message: display.message,\n    ...(provider === undefined ? {} : { provider }),\n'),
          ('      message: failure.message,\n',
           '      message: failure.message,\n'
           '      ...(failure.provider === undefined ? {} : { provider: failure.provider }),\n'))
    patch(chat + 'chat/MessageItem.tsx',
          ("import css from './MessageItem.module.css'",
           "import { boxModelFailure } from '../box-model-failure.ts'\nimport css from './MessageItem.module.css'"),
          ('  t: ChatViewSlotProps[\'t\'],\n): string {\n',
           '  t: ChatViewSlotProps[\'t\'],\n  provider?: string,\n): string {\n'
           '  const boxFailure = boxModelFailure(code, message, provider)\n'
           '  if (boxFailure !== undefined) return t(boxFailure)\n'),
          ('failureMessage(node.failure.message, node.failure.code, t)',
           'failureMessage(node.failure.message, node.failure.code, t, node.provider)'),
          ('failureMessage(node.message, node.code, t)',
           'failureMessage(node.message, node.code, t, node.provider)'),
          ("{node.code !== undefined && node.code !== 'INTERRUPTED' && <code",
           "{node.code !== undefined && node.code !== 'INTERRUPTED'\n"
           '        && boxModelFailure(node.code, node.message, node.provider) === undefined && <code'))

    patch(contract + 'request-inspection.ts',
          ('  errorCode?: string\n', '  errorCode?: string\n  errorProvider?: string\n'))
    patch(trajectory + 'trajectory-contract.ts',
          ('    readonly errorCode?: string\n',
           '    readonly errorCode?: string\n    readonly errorProvider?: string\n'))
    patch(trajectory + 'trajectory-assistant-definition.ts',
          ('interface RetryValue {\n', 'interface RetryValue {\n  readonly provider: string\n'),
          ('        error: state.retry.message,\n', '        error: state.retry.message,\n        errorProvider: state.retry.provider,\n'),
          ('      retry: {\n        message: failure.message,', '      retry: {\n        provider: data.provider,\n        message: failure.message,'),
          ('  readonly errorCode?: string\n', '  readonly errorCode?: string\n  readonly errorProvider?: string\n'),
          ("    const failure = reason.kind === 'error' ? displayFailure(reason.error) : undefined\n",
           "    const failure = reason.kind === 'error' ? displayFailure(reason.error) : undefined\n"
           "    const errorProvider = reason.kind === 'error' ? reason.provider : undefined\n"),
          ('        error: failure.message,\n',
           '        error: failure.message,\n        ...(errorProvider === undefined ? {} : { errorProvider }),\n'),
          ('      ...(context.state.errorCode === undefined ? {} : { errorCode: context.state.errorCode }),\n',
           '      ...(context.state.errorCode === undefined ? {} : { errorCode: context.state.errorCode }),\n'
           '      ...(context.state.errorProvider === undefined ? {} : { errorProvider: context.state.errorProvider }),\n'))
    patch(trajectory + 'trajectory-snapshot-builder.ts',
          ('error?: string; errorCode?: string }[],', 'error?: string; errorCode?: string; errorProvider?: string }[],'),
          ('    requests[index] = {\n      ...request,\n      completedAt: request.completedAt ?? ending.time,\n',
           '    const { errorProvider: _retryProvider, errorCode: _retryCode, ...requestFields } = request\n'
           '    requests[index] = {\n      ...requestFields,\n      completedAt: request.completedAt ?? ending.time,\n'),
          ('      ...(ending.errorCode === undefined ? {} : { errorCode: ending.errorCode }),\n',
           '      ...(ending.errorCode === undefined ? {} : { errorCode: ending.errorCode }),\n'
           '      ...(ending.errorProvider === undefined ? {} : { errorProvider: ending.errorProvider }),\n'),
          ('      errorCode?: string\n', '      errorCode?: string\n      errorProvider?: string\n'),
          ('        ...(data.errorCode === undefined ? {} : { errorCode: data.errorCode }),\n',
           '        ...(data.errorCode === undefined ? {} : { errorCode: data.errorCode }),\n'
           '        ...(data.errorProvider === undefined ? {} : { errorProvider: data.errorProvider }),\n'))
    patch(trajectory + 'TrajectoryView.tsx',
          ('          ...(request?.errorCode === undefined ? {} : { errorCode: request.errorCode }),\n',
           '          ...(request?.errorCode === undefined ? {} : { errorCode: request.errorCode }),\n'
           '          ...(request?.errorProvider === undefined ? {} : { errorProvider: request.errorProvider }),\n'))
    patch(trajectory + 'TrajectoryTable.tsx',
          ("import css from './TrajectoryTable.module.css'",
           "import { boxModelFailure } from './box-model-failure.ts'\nimport css from './TrajectoryTable.module.css'"),
          ('  errorCode?: string\n', '  errorCode?: string\n  errorProvider?: string\n'),
          ('function requestErrorMessage(\n',
           'function requestBoxFailure(request: TrajectoryRequestNumber) {\n'
           '  return boxModelFailure(request.errorCode, request.error,\n'
           '    request.errorProvider ?? request.provider ?? request.requestConfig?.provider)\n'
           '}\n\nfunction requestErrorMessage(\n'),
          ("  request: Pick<TrajectoryRequestNumber, 'error' | 'errorCode'>,",
           "  request: TrajectoryRequestNumber,"),
          ("  if (request.errorCode === 'AUTH') return t('details.failure.auth')",
           '  const boxFailure = requestBoxFailure(request)\n'
           '  if (boxFailure !== undefined) return t(boxFailure)\n'
           "  if (request.errorCode === 'AUTH') return t('details.failure.auth')"),
          ('                  {(selectedRequestInfo.provider\n',
           '                  {requestBoxFailure(selectedRequestInfo) === undefined && (selectedRequestInfo.provider\n'),
          ('                  {(selectedRequestInfo.model\n',
           '                  {requestBoxFailure(selectedRequestInfo) === undefined && (selectedRequestInfo.model\n'))

    patch('packages/llm/llm-retry/tests/retry.spec.ts',
          ("  it('delegates when no final adapter served the failed request', async () => {",
           "  it.each(['mock', 'quantum-box-device'])('delegates when no final adapter served %s', async provider => {"),
          ("SessionId('retry-no-serving-policy'), {\n      provider: 'mock',",
           "SessionId('retry-no-serving-policy'), {\n      provider,"),
          ("      expect(end.data.reason.error.message).toContain('no adapter registered for provider')\n",
           '''      expect(end.data.reason.error.message).toBe('no adapter registered for provider "' + provider + '"')
      expect(end.data.reason.provider).toBe(provider === 'quantum-box-device' ? provider : undefined)
'''),
          ("  it('selects policy by the failed request provider', async () => {",
           '''  it('records the actual box route after a partial stream loses its connection', async () => {
    const provider = 'quantum-box-device'
    const failedAttempt: StreamChunk[] = [
      { type: 'block-start', index: 0, blockType: 'text' },
      { type: 'text-delta', index: 0, text: 'partial response' },
      { type: 'block-end', index: 0, block: { type: 'text', text: 'partial response' } },
      { type: 'finish', reason: { kind: 'error', failure: { code: 'TRANSPORT', message: 'fetch failed' } } },
    ]
    const adapter = new ScriptedAdapter([failedAttempt, failedAttempt, textResponse('recovered')])
    const mounted = await harness(adapter, { [provider]: normalConfig({ maxRetries: 1 }) })
    context = mounted.ctx
    context.llm.registerAdapter([provider], adapter)
    const agent = await context.agentLoop.create(SessionId('box-stream-disconnect'), { provider, model: 'mock' })
    const reply = (text: string) => agent.followup(createUserMessage({
      content: [{ type: 'text', text }], source: { kind: 'user' },
    }))
    const interrupted = waitForIdle(context, agent)
    reply('try once')
    await interrupted
    expect(agent.session.snapshotEvents().at(-1)).toMatchObject({
      type: 'turn/end',
      data: { reason: { kind: 'error', provider, error: { code: 'TRANSPORT', message: 'fetch failed' } } },
    })
    const recovered = waitForIdle(context, agent)
    reply('try after the connection returns')
    await recovered
    expect(agent.session.snapshotEvents().at(-1)).toMatchObject({
      type: 'turn/end', data: { reason: { kind: 'completed' } },
    })
    expect(adapter.requests).toHaveLength(3)
  })

  it('selects policy by the failed request provider', async () => {'''))

    patch('packages/client/ui-trajectory/tests/table.client.spec.tsx',
          ("  it('localizes a sanitized AUTH request failure from its stable code', () => {",
           '''  it.each([
    ['TRANSPORT', 'fetch failed', '暂时无法连接盒子的 AI 服务。请检查盒子电源和网络，恢复连接后重试。', 'quantum-box-device'],
    ['TIMEOUT', 'socket timed out', '盒子的 AI 服务响应超时，请稍后重试。', 'quantum-box-device'],
    ['UNKNOWN_MODEL', 'unknown private-model', '盒子的 AI 模型暂不可用，请检查盒子连接后重试。', 'quantum-box-device'],
    ['NO_ADAPTER', 'no adapter registered for provider "quantum-box-device"', '盒子的 AI 模型暂不可用，请检查盒子连接后重试。', undefined],
    ['TRANSPORT', 'cloud connection closed', 'cloud connection closed', 'cloud-provider'],
  ] as const)('renders the appropriate trajectory request failure for %s', (errorCode, error, message, provider) => {
    const turns: readonly TrajectoryTurnModel[] = [{
      turn: 1,
      groups: [{ title: 'Step 1', cells: [{ index: 1, kind: 'message', text: 'response', timeSeconds: null }] }],
    }]
    render(
      <LocalizedTrajectoryTable turns={turns} {...FOLD_PROPS} t={tZh} renderSlot={renderNoImages} loadImage={loadImage}
        requestNumbers={[{
          turn: 1, step: 1, group: 'Step 1', number: 1, status: 'error', error, errorCode,
          ...(provider === undefined ? {} : { errorProvider: provider, provider, model: 'private-model' }),
        }]}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: tZh('request.label', { request: 1 }) }))
    const panel = within(screen.getByRole('tabpanel'))
    expect(panel.getByText(message)).toBeTruthy()
    if (message !== error) {
      expect(panel.queryByText(error)).toBeNull()
      expect(panel.queryByText('quantum-box-device')).toBeNull()
      expect(panel.queryByText('private-model')).toBeNull()
    }
  })

  it('localizes a sanitized AUTH request failure from its stable code', () => {'''))


def box_failure_chat_tests(text, replace_exact):
    anchor = "  it('renders every terminal failure inline with neutral quota copy and no transient notice', () => {"
    return replace_exact(text, anchor, '''  it.each([
    ['TRANSPORT', 'fetch failed', '暂时无法连接盒子的 AI 服务。请检查盒子电源和网络，恢复连接后重试。'],
    ['TIMEOUT', 'socket timed out', '盒子的 AI 服务响应超时，请稍后重试。'],
    ['UNKNOWN_MODEL', 'unknown private-model', '盒子的 AI 模型暂不可用，请检查盒子连接后重试。'],
    ['SERVER', 'gateway 503', '盒子的 AI 模型暂不可用，请检查盒子连接后重试。'],
  ] as const)('localizes Quantum Box %s in the turn and retry detail', (code, message, expected) => {
    const provider = 'quantum-box-device'
    const h = makeHarness({ nodes: [
      user(1, 'try'), { ...retry(2), provider, failure: { code, message } },
      { ...turnError(3, code), provider, message },
    ] })
    const view = render(<h.ChatView {...h.props} />)
    const disclosure = view.container.querySelector('details')
    if (disclosure === null) throw new Error('Missing model retry disclosure')
    disclosure.open = true
    expect(view.getAllByText(expected)).toHaveLength(2)
    expect(view.queryByText(message)).toBeNull()
    expect(view.queryByText(code)).toBeNull()
  })

  it.each(['NO_ADAPTER', 'UNKNOWN', undefined])('localizes an older Quantum Box missing-route error with code %s', code => {
    const old = 'no adapter registered for provider "quantum-box-device"'
    const other = 'no adapter registered for provider "other"'
    const h = makeHarness({ nodes: [
      user(1, 'try'), { ...turnError(2, code), message: old },
      { ...turnError(3, 'NO_ADAPTER'), message: other },
    ] })
    const view = render(<h.ChatView {...h.props} />)
    expect(view.getByText('盒子的 AI 模型暂不可用，请检查盒子连接后重试。')).toBeTruthy()
    expect(view.queryByText(old)).toBeNull()
    expect(view.getByText(other)).toBeTruthy()
    expect(view.getAllByText('NO_ADAPTER')).toHaveLength(1)
  })

''' + anchor)

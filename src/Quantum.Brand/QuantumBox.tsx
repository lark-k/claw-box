/** Quantum's pending device connection surface replaces the official account UI. */
import { useEffect, useId, useRef, useState } from 'react'
import { Button, Input, Menu, Modal, IconChevronRightOutlineRegular, IconEllipsisOutlineMedium, IconLinkOutlineRegular, IconSettingsOutlineMedium } from '@deepseek-ai/dsh-client-ui-primitives'
import type { HostObservable, InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type { ConfigForm } from '@deepseek-ai/dsh-client-ui-settings/client'
import type { BoxSettings } from '../box-settings.ts'
import { validBoxHost } from '../box-settings.ts'
import type { BoxKey } from './box-locales.ts'
import menuCss from './AccountMenu.module.css'
import css from './QuantumBox.module.css'

/** The only durable values are a pending address and port; credentials are not accepted here. */
export interface BoxInjected {
  hooks: { box: ConfigForm<BoxSettings> }
  save: (host: string, port: number, revision: number) => Promise<boolean>
  call?: (request: Record<string, unknown>) => Promise<unknown>
  ota?: boolean
}
type EditorProps = InjectFace<BoxInjected> & PropsLocale<'settings.box'>

function PendingBoxSettings({ useBox, save, t }: EditorProps) {
  const snapshot = useBox(value => value)
  const [draft, setDraft] = useState<{ host: string; port: string }>()
  const host = draft?.host ?? snapshot.value?.boxHost ?? ''
  const port = draft?.port ?? String(snapshot.value?.boxSshPort ?? 22)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<BoxKey>()
  const fieldId = useId()
  const update = (value: { host: string; port: string }) => { setDraft(value); setMessage(undefined) }
  const submit = async () => {
    const normalized = host.trim()
    if (!validBoxHost(normalized)) { setMessage('invalidHost'); return }
    if (!/^\d+$/u.test(port) || Number(port) < 1 || Number(port) > 65535) { setMessage('invalidPort'); return }
    if (snapshot.revision === undefined || !snapshot.writable) { setMessage('unavailable'); return }
    setBusy(true)
    setMessage(undefined)
    try {
      const accepted = await save(normalized, Number(port), snapshot.revision)
      setMessage(accepted ? 'saved' : 'failed')
      if (accepted) setDraft(undefined)
    } catch { setMessage('failed') } finally { setBusy(false) }
  }
  const error = message !== undefined && message !== 'saved'
  return <div className={css.editor}>
    <div className={css.device}>
      <span className={css.deviceIcon}><IconLinkOutlineRegular size={22} /></span>
      <div><h3>{t('heading')}</h3><span className={css.status}>{t('status')}</span></div>
    </div>
    <p className={css.pending}>{t('pending')}</p>
    <form noValidate onSubmit={event => { event.preventDefault(); void submit() }} className={css.form}>
      <label htmlFor={`${fieldId}-host`}>{t('host')}</label>
      <Input id={`${fieldId}-host`} value={host} disabled={busy} placeholder={t('hostPlaceholder')} autoComplete="off"
        aria-describedby={`${fieldId}-hint`} aria-invalid={message === 'invalidHost'}
        onChange={event => update({ host: event.target.value, port })} />
      <span id={`${fieldId}-hint`} className={css.hint}>{t('hostHint')}</span>
      <label htmlFor={`${fieldId}-port`}>{t('port')}</label>
      <Input id={`${fieldId}-port`} value={port} disabled={busy} inputMode="numeric" aria-invalid={message === 'invalidPort'}
        onChange={event => update({ host, port: event.target.value })} />
      <div className={css.feedback} aria-live="polite" role={error ? 'alert' : 'status'}>
        {message !== undefined ? t(message) : snapshot.status === 'unavailable' ? t('unavailable') : null}
      </div>
      <div className={css.actions}><Button type="submit" variant="primary" disabled={busy || snapshot.status !== 'ready' || !snapshot.writable}>
        {t(busy ? 'saving' : 'save')}
      </Button></div>
    </form>
  </div>
}

type NativeCall = NonNullable<BoxInjected['call']>
type BoxStatus = { connected: boolean; modelReady?: boolean }
type SetupStep = 'method' | 'connect' | 'models' | 'complete'
type ConnectionMode = 'wired' | 'wireless'
type Device = { address: string; name: string }
const steps: { id: SetupStep; label: BoxKey }[] = [
  { id: 'method', label: 'chooseMethod' },
  { id: 'connect', label: 'connect' },
  { id: 'models', label: 'prepareModel' },
]

const wirelessSetupPrompts = {
  WIFI_LOCATION_ACCESS_DENIED: {
    title: 'wifiLocationTitle', description: 'wifiLocationInstructions', notice: 'wifiLocationBlocked',
    openLabel: 'openLocationSettings', operation: 'open-location-settings',
  },
  BLUETOOTH_OFF: {
    title: 'bluetoothOffTitle', description: 'bluetoothInstructions', notice: 'bluetoothOff',
    openLabel: 'openBluetoothSettings', operation: 'open-bluetooth-settings',
  },
} as const

function getStatus(value: unknown): BoxStatus | undefined {
  if (typeof value === 'object' && value !== null && 'connected' in value && typeof value.connected === 'boolean')
    return value as BoxStatus
}

function StepIndicator({ step, t }: { step: SetupStep; t: EditorProps['t'] }) {
  const current = step === 'complete' ? steps.length : steps.findIndex(item => item.id === step)
  return <ol className={css.steps}>
    {steps.map(({ id, label }, index) => <li key={id} aria-current={id === step ? 'step' : undefined}
      className={index < current ? css.completedStep : undefined}>
      <span aria-hidden="true">{index < current ? '✓' : index + 1}</span>
      {t(label)}{index < current && <span className={css.visuallyHidden}>{t('stepComplete')}</span>}
    </li>)}
  </ol>
}

function DesktopBoxSetup({ call, t, onFinish }: { call: NativeCall; t: EditorProps['t']; onFinish: (() => void) | undefined }) {
  const [step, setStep] = useState<SetupStep>('method')
  const [mode, setMode] = useState<ConnectionMode>()
  const [status, setStatus] = useState<BoxStatus>()
  const [activity, setActivity] = useState<BoxKey>()
  const [error, setError] = useState('')
  const [errorBySearch, setErrorBySearch] = useState(false)
  const [setupIssue, setSetupIssue] = useState<{ code: keyof typeof wirelessSetupPrompts; settingsFailed?: boolean }>()
  const [password, setPassword] = useState('')
  const [wifiPassword, setWifiPassword] = useState('')
  const [ssid, setSsid] = useState('')
  const [devices, setDevices] = useState<Device[]>([])
  const [device, setDevice] = useState('')
  const [wifiOpen, setWifiOpen] = useState(false)
  const fieldId = useId()
  const lifetime = useRef<AbortController>()
  const running = useRef(false)
  const revision = useRef(0)
  const completionHeading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (step === 'complete') completionHeading.current?.focus()
  }, [step])

  useEffect(() => {
    const controller = new AbortController()
    lifetime.current = controller
    const refresh = () => {
      if (running.current) return
      const readRevision = revision.current
      void call({ op: 'status' }).then(value => {
        if (!controller.signal.aborted && !running.current && readRevision === revision.current) setStatus(getStatus(value))
      }).catch(() => {})
    }
    refresh()
    const timer = setInterval(refresh, 5000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [call])

  const run = async (label: BoxKey, fallback: BoxKey, action: (signal: AbortSignal) => Promise<void>) => {
    const signal = lifetime.current?.signal
    if (signal === undefined || signal.aborted || running.current) return
    running.current = true
    revision.current++
    setActivity(label)
    setError('')
    setErrorBySearch(label === 'scanning')
    try {
      await action(signal)
    } catch (cause) {
      if (!signal.aborted) {
        showError(cause, fallback)
      }
    } finally {
      running.current = false
      if (!signal.aborted) setActivity(undefined)
    }
  }

  const showError = (cause: unknown, fallback: BoxKey) => {
    const message = cause instanceof Error
      ? cause.message.replace(/^Error invoking remote method 'quantum-box:call': Error: /u, '')
      : ''
    if (message === 'WIFI_LOCATION_ACCESS_DENIED' || message === 'BLUETOOTH_OFF') {
      if (message === 'WIFI_LOCATION_ACCESS_DENIED') setSsid('')
      else { setDevices([]); setDevice('') }
      setSetupIssue({ code: message })
      setError(t(wirelessSetupPrompts[message].notice))
      return
    }
    setError(/\p{Script=Han}/u.test(message) ? message : t(fallback))
  }

  const scanWireless = () => run('scanning', 'scanFailed', async signal => {
    setDevices([])
    setDevice('')
    setSsid('')
    // Check Wi-Fi before the Bluetooth scan so permission errors appear immediately.
    const wifi = await call({ op: 'current-wifi' })
    if (signal.aborted) return
    if (typeof wifi === 'object' && wifi !== null && 'name' in wifi && typeof wifi.name === 'string')
      setSsid(wifi.name)
    const nearby = await call({ op: 'discover' })
    if (signal.aborted) return
    const found = Array.isArray(nearby) ? nearby as Device[] : []
    setDevices(found)
    // The companion lists boxes by signal strength.
    setDevice(found.find(item => item.address === device)?.address ?? found[0]?.address ?? '')
    if (found.length === 0) setError(t('noBoxes'))
  })

  const choose = (next: ConnectionMode) => {
    setMode(next)
    setStep('connect')
    setError('')
    setWifiOpen(false)
    if (next === 'wireless') void scanWireless()
  }

  const prepare = async (signal: AbortSignal) => {
    setStep('models')
    setActivity('preparingModel')
    try {
      const result = getStatus(await call({ op: 'prepare-models' }))
      if (signal.aborted) return
      if (result?.connected === false) {
        setStatus(result)
        setStep(mode === undefined ? 'method' : 'connect')
        setError(t('connectionLost'))
        return
      }
      if (result?.modelReady !== true) throw new Error(t('prepareModelFailed'))
      setStatus(result)
      setStep('complete')
    } catch (cause) {
      if (!signal.aborted) showError(cause, 'prepareModelFailed')
    }
  }

  const pair = () => run('connecting', 'connectionFailed', async signal => {
    const request = mode === 'wired'
      ? { op: 'pair-wired', host: '192.168.137.2', port: 22, password }
      : { op: 'pair-wireless', address: device, port: 22, wifi: { password: wifiOpen ? '' : wifiPassword } }
    let result: BoxStatus | undefined
    try {
      result = getStatus(await call(request))
    } finally {
      if (!signal.aborted) { setPassword(''); setWifiPassword('') }
    }
    if (signal.aborted) return
    if (result?.connected !== true) throw new Error(t('connectionFailed'))
    setStatus(result)
    await prepare(signal)
  })

  if (step === 'complete') return <div className={css.editor}>
    <StepIndicator step={step} t={t} />
    <div className={css.completion}>
      <h3 ref={completionHeading} tabIndex={-1} aria-describedby={`${fieldId}-complete`}>{t('setupComplete')}</h3>
      <p id={`${fieldId}-complete`}>{t('setupCompleteDescription')}</p>
    </div>
    <div className={css.actions}>
      <Button type="button" variant="primary" onClick={onFinish}>{t('finish')}</Button>
    </div>
  </div>

  const busy = activity !== undefined
  const scanning = activity === 'scanning'
  const connectingBox = activity === 'connecting' || activity === 'preparingModel'
  const connected = status?.connected === true
  const currentModelReady = connected && status.modelReady === true
  const canConnect = !busy && (mode === 'wired' ? !!password : !!device && !!ssid && (wifiOpen || !!wifiPassword))
  return <div className={css.editor}>
    <StepIndicator step={step} t={t} />
    {step === 'method' && <>
      {connected && <div className={css.connectedState}>
        <span className={css.connectionLabel} data-ready={currentModelReady} role="status">
          {t(currentModelReady ? 'connected' : 'modelPending')}
        </span>
        <Button type="button" variant="outline" disabled={busy} onClick={() => {
          void run('disconnecting', 'disconnectFailed', async signal => {
            const result = await call({ op: 'disconnect' })
            if (!signal.aborted) setStatus(getStatus(result))
          })
        }}>{t('disconnect')}</Button>
      </div>}
      {connected && !currentModelReady && <Button type="button" disabled={busy}
        onClick={() => { void run('preparingModel', 'prepareModelFailed', prepare) }}>{t('resumeModel')}</Button>}
      <div className={css.methodChoices}>
        {(['wired', 'wireless'] as const).map(method => (
          <button key={method} className={css.methodCard} type="button" disabled={busy}
            aria-labelledby={`${fieldId}-${method}-label`} aria-describedby={`${fieldId}-${method}-hint`}
            onClick={() => choose(method)}>
            <span className={css.methodIcon} aria-hidden="true">
              {method === 'wired' ? <IconLinkOutlineRegular size={22} /> : <span className={css.wifiIcon} />}
            </span>
            <span className={css.methodCopy}>
              <strong id={`${fieldId}-${method}-label`}>{t(method)}</strong>
              <span id={`${fieldId}-${method}-hint`}>{t(method === 'wired' ? 'wiredDescription' : 'wirelessDescription')}</span>
            </span>
            <span className={css.methodArrow} aria-hidden="true"><IconChevronRightOutlineRegular size={16} /></span>
          </button>
        ))}
      </div>
    </>}
    {step === 'connect' && <form className={css.form} onSubmit={event => { event.preventDefault(); if (canConnect) void pair() }}>
      {mode === 'wired' ? <>
        <p className={css.hint}>{t('wiredGuide')}</p>
        <details className={css.hint}><summary>{t('connectionHelp')}</summary><p>{t('wiredManualIp')}</p></details>
        <label htmlFor={`${fieldId}-password`}>{t('adminPassword')}</label>
        <Input id={`${fieldId}-password`} type="password" value={password} disabled={busy} autoComplete="off"
          onChange={event => setPassword(event.target.value)} />
      </> : <>
        <div className={css.boxPickerHeading}>
          <label htmlFor={`${fieldId}-device`}>{t('selectBox')}</label>
          {scanning && <span className={css.activity} role="status">
            <span aria-hidden="true" className={css.spinner} />{t('scanning')}
          </span>}
        </div>
        <select id={`${fieldId}-device`} value={device} disabled={busy || devices.length === 0} onChange={event => setDevice(event.target.value)}>
          <option value="">{t('selectBox')}</option>
          {devices.map(item => <option key={item.address} value={item.address}>{item.name}</option>)}
        </select>
        <Button type="button" disabled={busy} onClick={() => { void scanWireless() }}>{t('scanAgain')}</Button>
        {errorBySearch && error && <div className={css.searchError} role="alert">{error}</div>}
        <label htmlFor={`${fieldId}-ssid`}>{t('wifiSsid')}</label>
        <Input id={`${fieldId}-ssid`} value={ssid} readOnly />
        <label><input className={css.checkbox} type="checkbox" checked={wifiOpen} disabled={busy}
          onChange={event => { setWifiOpen(event.target.checked); setWifiPassword('') }} /> {t('openWifi')}</label>
        {!wifiOpen && <>
          <label htmlFor={`${fieldId}-wifi`}>{t('wifiPassword')}</label>
          <Input id={`${fieldId}-wifi`} type="password" value={wifiPassword}
            data-wifi-scan-pending={scanning ? '' : undefined} disabled={busy && !scanning} readOnly={scanning}
            aria-describedby={scanning ? `${fieldId}-wifi-wait` : undefined} autoComplete="off"
            onChange={event => { if (!busy) setWifiPassword(event.target.value) }} />
          {scanning && <p id={`${fieldId}-wifi-wait`} className={css.hint}>{t('wifiScanPending')}</p>}
        </>}
      </>}
      <div className={css.actions}>
        <Button type="button" disabled={busy} onClick={() => {
          setStep('method'); setError(''); setPassword(''); setWifiPassword('')
        }}>{t('back')}</Button>
        <Button type="submit" variant="primary" disabled={!canConnect}>
          {t(error && activity === undefined && (mode === 'wired' || device && ssid) ? 'retry' : 'connect')}
        </Button>
      </div>
    </form>}
    {step === 'models' && !busy && error && <div className={css.actions}>
      <Button type="button" variant="primary" onClick={() => { void run('preparingModel', 'prepareModelFailed', prepare) }}>{t('retry')}</Button>
    </div>}
    {connectingBox && <progress className={css.connectionProgress} max={3} value={step === 'models' ? 2 : 1}
      aria-label={t('connectionProgress')} aria-valuetext={t(activity)} />}
    {activity && !scanning && <div className={css.activity} role="status"><span aria-hidden="true" className={css.spinner} />{t(activity)}</div>}
    {error && !errorBySearch && <div className={css.connectionError} role="alert">{error}</div>}
    {setupIssue !== undefined && <Modal open title={t(wirelessSetupPrompts[setupIssue.code].title)} closeLabel={t('close')}
      description={t(wirelessSetupPrompts[setupIssue.code].description)} onClose={() => setSetupIssue(undefined)}
      footer={<>
        <Button type="button" onClick={() => { setSetupIssue(undefined); void scanWireless() }}>{t('setupSettingsRetry')}</Button>
        <Button type="button" variant="primary" data-modal-autofocus onClick={() => {
          const signal = lifetime.current?.signal
          void call({ op: wirelessSetupPrompts[setupIssue.code].operation }).catch(() => {
            if (!signal?.aborted) setSetupIssue(current => current === setupIssue ? { ...current, settingsFailed: true } : current)
          })
        }}>{t(wirelessSetupPrompts[setupIssue.code].openLabel)}</Button>
      </>}>
      {setupIssue.settingsFailed && <div className={css.connectionError} role="alert">{t('openSetupSettingsFailed')}</div>}
    </Modal>}
  </div>
}

export function BoxEditor({ onFinish, ...props }: EditorProps & { onFinish?: () => void }) {
  if (props.call === undefined) return <PendingBoxSettings {...props} />
  return <>
    <DesktopBoxSetup call={props.call} t={props.t} onFinish={onFinish} />
    {props.ota && <BoxUpdates call={props.call} t={props.t} />}
  </>
}

type UpdateStatus = { enabled: boolean; offline?: boolean; mismatch?: boolean; phase?: string; progress?: number }
type UpdateOffer = { desktop: string; box: string; target: string; ahead: boolean; updateDesktop: boolean; updateBox: boolean }

function BoxUpdates({ call, t }: { call: NativeCall; t: EditorProps['t'] }) {
  const [state, setState] = useState<UpdateStatus>()
  const [offer, setOffer] = useState<UpdateOffer>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let disposed = false
    let polling = false
    const refresh = async () => {
      if (polling) return
      polling = true
      try {
        const value = await call({ op: 'update-state' }) as UpdateStatus
        if (!disposed) setState(value)
      } catch { /* Reconnection refreshes the update state. */ }
      finally { polling = false }
    }
    void refresh()
    const interval = setInterval(() => { void refresh() }, 2000)
    return () => { disposed = true; clearInterval(interval) }
  }, [call])
  if (state?.enabled !== true) return null
  const run = async (install: boolean) => {
    setBusy(true)
    setError('')
    try {
      if (install && offer !== undefined) {
        await call({ op: 'update-install', target: offer.target })
        setOffer(undefined)
      } else {
        setOffer(await call({ op: 'update-check' }) as UpdateOffer | undefined)
      }
    } catch {
      setError(t('otaFailed'))
    } finally { setBusy(false) }
  }
  const phases: Record<string, BoxKey> = {
    downloading_windows: 'otaDownloadWindows', verifying_windows: 'otaVerifyWindows',
    starting_box: 'otaStartBox', box_queued: 'otaStartBox', box_verifying: 'otaVerifyBox',
    box_downloading: 'otaDownloadBox', box_activating: 'otaRestartBox', box_checking_health: 'otaHealth',
    box_rolling_back: 'otaRollback', reconnecting: 'otaReconnect', installing_windows: 'otaInstallWindows',
    succeeded: 'otaComplete', deferred: 'otaDeferred',
  }
  const phase = state.phase === undefined ? undefined : phases[state.phase]
  return <div className={css.editor} aria-label={t('otaTitle')}>
    <h3>{t(state.mismatch ? 'otaRequired' : 'otaTitle')}</h3>
    {state.offline && <p>{t('otaManual')}</p>}
    {offer && <div role="status">
      <p>{t('otaWindows')}: {offer.desktop} · {t('otaBox')}: {offer.box} · {t('otaTarget')}: {offer.target}</p>
      <p>{t(offer.ahead ? 'otaAhead' : offer.updateBox
        ? (offer.updateDesktop ? 'otaBoth' : 'otaBoxOnly')
        : (offer.updateDesktop ? 'otaWindowsOnly' : 'otaCurrent'))}</p>
    </div>}
    {phase !== undefined && <p role="status">{t(phase)}{state.phase === 'downloading_windows' && state.progress !== undefined && ` ${Math.round(state.progress)}%`}</p>}
    {error && <p role="alert">{error}</p>}
    <div className={css.actions}>
      <Button disabled={busy || state.offline} onClick={() => { void run(false) }}>{t('otaCheck')}</Button>
      {offer && !offer.ahead && (offer.updateBox || offer.updateDesktop) &&
        <Button variant="primary" disabled={busy || state.offline} onClick={() => { void run(true) }}>{t('otaInstall')}</Button>}
    </div>
  </div>
}

export function QuantumBoxSection({ close, ...props }: EditorProps & PropsRuntime<'settings.section'>) {
  return <section className={css.section} aria-label={props.t('title')}><BoxEditor {...props} onFinish={close} /></section>
}

type UpdateRequiredProps = PropsRuntime<'shell.overlay'> & PropsLocale<'settings.box'> & InjectFace<{
  hooks: { updateRequired: HostObservable<boolean> }
  call: NativeCall
}>

export function QuantumUpdateRequired({ useUpdateRequired, call, t }: UpdateRequiredProps) {
  const required = useUpdateRequired(value => value)
  const [dismissed, setDismissed] = useState(false)
  useEffect(() => { if (!required) setDismissed(false) }, [required])
  if (!required || dismissed) return null
  return <Modal open title={t('otaRequired')} closeLabel={t('close')} onClose={() => setDismissed(true)} className={css.dialog as string}>
    <BoxUpdates call={call} t={t} />
  </Modal>
}

/** The More menu never calls account APIs or opens a platform login URL. */
export function QuantumBoxMenu({ wide, openSettings, settingsShortcut, ...props }: EditorProps & PropsRuntime<'settings.launcher'>) {
  const [open, setOpen] = useState(false)
  const [dialog, setDialog] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const { t } = props
  return <div className={menuCss.root}>
    <Menu open={open} side="top" portal autoFocus className={menuCss.anchor} listClassName={menuCss.signedOutMenu}
      anchor={<button ref={trigger} type="button" className={menuCss.trigger} data-collapsed={!wide} data-signed-out="true"
        aria-label={t('menu')} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        <IconEllipsisOutlineMedium size={14} />{wide && <span className={menuCss.label}>{t('menu')}</span>}
      </button>}
      items={[
        { id: 'settings', label: t('settings'), icon: <IconSettingsOutlineMedium size={16} />,
          ...(settingsShortcut === undefined ? {} : { shortcut: settingsShortcut }) },
        { id: 'box', label: t('title'), icon: <IconLinkOutlineRegular size={16} /> },
      ]}
      onClose={() => setOpen(false)} onSelect={id => {
        setOpen(false)
        trigger.current?.focus()
        if (id === 'settings') openSettings()
        else setDialog(true)
      }} />
    <Modal open={dialog} title={t('title')} closeLabel={t('close')} onClose={() => setDialog(false)} className={css.dialog as string}>
      {dialog && <BoxEditor {...props} onFinish={() => setDialog(false)} />}
    </Modal>
  </div>
}

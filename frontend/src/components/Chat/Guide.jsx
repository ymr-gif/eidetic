import { usePanelProps } from './PanelPropsContext.js'

const APPS = ['google_drive', 'google_calendar', 'gmail']

export default function Guide() {
  const { onboarding: o, integ } = usePanelProps()
  if (!o.onboardingOpen) return null
  const step = Math.min(o.currentStep, 2)
  return (
    <div className="col">
      <div className="guide card" role="group" aria-label="Getting started">
        <span className="sm">{step + 1} of 3</span>
        {step === 0 && <>
          <span className="grow"><b>Welcome to Eidetic.</b>Ask a question or add a file. It keeps what matters for next time.</span>
          <button type="button" className="btn" onClick={o.nextStep}>Get started</button>
        </>}
        {step === 1 && <form className="row grow" noValidate onSubmit={e => { e.preventDefault(); o.saveEmail() }}>
          <span className="grow"><b>Add an email.</b>For notifications and account recovery.</span>
          <input type="email" aria-label="Email" placeholder="you@example.com" value={o.email} onChange={e => o.setEmail(e.target.value)} />
          {o.emailError && <span className="bad" role="alert">{o.emailError}</span>}
          <button className="btn" disabled={o.emailSaving}>{o.emailSaving ? 'Saving...' : 'Save'}</button>
          <button type="button" className="text" onClick={o.nextStep}>Skip</button>
        </form>}
        {step === 2 && <>
          <span className="grow"><b>Connect your apps.</b>Optional. You can do it later in Settings.</span>
          {APPS.map(type => {
            const on = integ.connectedTypes.has(type)
            return <button key={type} type="button" className="line" disabled={on} onClick={() => integ.startOAuth(type)}>{integ.CONNECTOR_LABELS[type]}{on ? ' (connected)' : ''}</button>
          })}
          {(integ.errorMsg || integ.popupBlocked) && <span className="bad" role="alert">{integ.errorMsg || 'Popup blocked. Allow popups for this site and try again.'}</span>}
          <button type="button" className="btn" onClick={o.completeOnboarding}>Finish</button>
        </>}
        <button type="button" className="text" onClick={o.skipOnboarding}>Leave</button>
      </div>
    </div>
  )
}

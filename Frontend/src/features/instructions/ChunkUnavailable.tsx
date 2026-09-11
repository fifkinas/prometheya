import { Button } from '@/components/ui';

/**
 * What a screen shows in place of code the service worker did not precache
 * and the network could not deliver («З-11», review of 11.09.2026).
 *
 * The instructions viewer, the markdown renderer and three.js are left out of
 * the precache (`vite.config.ts`), so on a phone or a station that has lost
 * its server their lazy import fails. React.lazy remembers that failure for
 * the life of the page: opening the same thing again gets the same fallback,
 * never a second import. So the repair is a reload — a fresh page imports
 * afresh — and the button does exactly that rather than promising a retry it
 * cannot make.
 *
 * Its own small module, imported statically by the cabinet, the route table,
 * the media viewer and the markdown body, so it always lands in precached code.
 */
export function ChunkUnavailable() {
    return (
        <div className="flex flex-col items-start gap-3">
            <p role="alert" className="text-sm font-semibold text-danger">
                Немає зв&apos;язку із сервером. Перевірте мережу та спробуйте ще раз.
            </p>
            <Button variant="secondary" size="sm" onClick={() => window.location.reload()}>
                Спробувати ще раз
            </Button>
        </div>
    );
}

/**
 * The `/instructions` route when its chunk cannot be had: the page's own frame
 * around `ChunkUnavailable`, so an offline phone that opens a link to an
 * instruction gets a sentence and a way back rather than the root error screen.
 */
export function InstructionsPageUnavailable() {
    return (
        <div className="mx-auto flex min-h-screen w-full max-w-3xl flex-col gap-5 bg-canvas p-5 pb-8">
            <header className="pt-2">
                <h1 className="text-2xl font-semibold tracking-tight text-ink">Інструкції</h1>
            </header>
            <ChunkUnavailable />
        </div>
    );
}

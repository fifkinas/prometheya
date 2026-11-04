import { Button } from './Button';

/**
 * A read that failed: what failed, and the way to try again. Over a list already
 * on screen the button says a try is running, since the retries behind one press
 * take about eight seconds and a press that changes nothing reads as a dead
 * button. With no list yet, the skeleton says it instead.
 *
 * `quiet` is for a list a worker is still picking from: a status and no red,
 * because red at a table means a refused scan or print and this stops nothing.
 * The amber is the edge and the words are ink, since `text-warning` is 3.2:1 on
 * the light theme's white. The button is the 44 px one, since `sm` is 36 px on a
 * kiosk. `textClass` carries a station's scale.
 */
export function LoadFailed({
    text,
    onRetry,
    busy = false,
    quiet = false,
    textClass = 'text-sm',
}: {
    text: string;
    onRetry: () => void;
    busy?: boolean;
    quiet?: boolean;
    textClass?: string;
}) {
    return (
        <div
            className={`flex flex-col items-start gap-2 ${quiet ? 'border-l-4 border-warning pl-3' : ''}`}
        >
            <p
                role={quiet ? 'status' : 'alert'}
                className={`m-0 font-semibold ${textClass} ${quiet ? 'text-ink' : 'text-danger'}`}
            >
                {text}
            </p>
            <Button variant="outline" size={quiet ? 'md' : 'sm'} isLoading={busy} onClick={onRetry}>
                Завантажити ще раз
            </Button>
        </div>
    );
}

import { Button } from '@/components/ui';

/**
 * A read on «Пристрої» that failed: what failed, and the way to try again. Over a
 * list already on screen the button says a try is running, since the retries
 * behind one press take about eight seconds and a press that changes nothing
 * reads as a dead button. With no list yet, the skeleton says it instead.
 */
export default function LoadFailed({
    text,
    onRetry,
    busy = false,
}: {
    text: string;
    onRetry: () => void;
    busy?: boolean;
}) {
    return (
        <div className="flex flex-col items-start gap-2">
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {text}
            </p>
            <Button variant="outline" size="sm" isLoading={busy} onClick={onRetry}>
                Завантажити ще раз
            </Button>
        </div>
    );
}

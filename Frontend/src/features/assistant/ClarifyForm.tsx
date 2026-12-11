import type { AssistantSource } from '@/api/assistant.api';
import { Button } from '@/components/ui';

/**
 * «Де шукати» («ПМ-2b», P-195.3 and .4): the panel or the internet, drawn
 * under the composer and under the question form while the search is on;
 * and the hint said while the internet is picked. The form itself is
 * `useClarifyForm`.
 */

const SOURCE_LABELS: Record<AssistantSource, string> = {
    panel: 'У панелі',
    web: 'В інтернеті',
};

export const WEB_HINT =
    'З пошуком в інтернеті запит бачить і пошуковий сервіс: не пишіть назв клієнтів, імен і цифр заводу.';

/** «Де шукати»: «У панелі» | «В інтернеті»; drawn only while the search is on. */
export function SourcePicker({
    value,
    onChange,
    disabled = false,
}: {
    value: AssistantSource;
    onChange: (source: AssistantSource) => void;
    disabled?: boolean;
}) {
    return (
        <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-ink-muted">Де шукати</span>
            <div className="flex gap-1" role="group" aria-label="Де шукати">
                {(Object.keys(SOURCE_LABELS) as AssistantSource[]).map((source) => (
                    <Button
                        key={source}
                        size="sm"
                        variant={value === source ? 'secondary' : 'ghost'}
                        aria-pressed={value === source}
                        disabled={disabled}
                        onClick={() => onChange(source)}
                    >
                        {SOURCE_LABELS[source]}
                    </Button>
                ))}
            </div>
        </div>
    );
}

import type { StationView } from '@/api/production.api';

import type { StationChrome } from '../stationChrome';
import { DeskButton } from './DeskButton';

interface DeskPersonPaneProps {
    view: StationView;
    chrome: StationChrome;
    onClose: () => void;
}

/**
 * «Р-27w-1» (P-217 W7): «Змінити людину», the three ways a table changes
 * hands, which today's header kept as three buttons on its first line.
 * «Звільнити стіл» opens the badge's window as before («КЯ-7»: the holder's
 * badge is the second step, so a passer-by's tap frees nothing); «QR входу»
 * and «Увійти паролем» open today's windows.
 */
export default function DeskPersonPane({ view, chrome, onClose }: DeskPersonPaneProps) {
    const name = view.binding?.full_name ?? '';
    const close = (then: () => void) => () => {
        onClose();
        then();
    };
    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
            <div className="flex h-dk-target shrink-0 items-center justify-between">
                <h2 className="text-dk-title font-bold text-ink">Змінити людину</h2>
                <DeskButton size="small" onClick={onClose}>
                    Закрити
                </DeskButton>
            </div>
            <p className="shrink-0 text-dk-label text-ink-muted">
                {`За столом: ${name}. Щоб стіл узяв інший, спершу звільніть його або увійдіть іншою людиною.`}
            </p>
            <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
                <PaneRow
                    label="Звільнити стіл"
                    hint="Потім прикладіть свій бейдж до сканера."
                    onClick={close(chrome.badge.askRelease)}
                />
                {chrome.offerQr && (
                    <PaneRow
                        label="QR входу"
                        hint="Код для телефону іншої людини."
                        onClick={close(chrome.openQr)}
                    />
                )}
                <PaneRow
                    label="Увійти паролем"
                    hint="Для того, у кого телефон у шафці."
                    onClick={close(chrome.openLogin)}
                />
            </div>
        </div>
    );
}

function PaneRow({ label, hint, onClick }: { label: string; hint: string; onClick: () => void }) {
    return (
        <button
            type="button"
            onClick={onClick}
            className="flex min-h-dk-action shrink-0 flex-col items-start justify-center rounded-xl bg-surface-raised px-[3vmin] py-[1vmin] text-left hover:bg-surface-hover"
        >
            <span className="text-dk-head font-semibold text-ink">{label}</span>
            <span className="text-dk-body text-ink-muted">{hint}</span>
        </button>
    );
}

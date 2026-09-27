import type { EnrollmentCode } from '@/api/staff.api';
import { Button } from '@/components/ui';

/**
 * The code, and the lines somebody types on the table's PC.
 *
 * Shown once and stored nowhere readable: the server keeps a hash of it for
 * fifteen minutes, so this block is the only place the code ever exists in
 * plain form. Hence the whole command beside it — a person who has to
 * remember nine characters while walking to another room is a person who
 * comes back for a second code.
 *
 * Two forms since «С-3»: a PC that has never run the agent gets `bootstrap.sh`
 * (install, enrol and start in one line), and a PC that has — after a revoke,
 * or a lost key — the two lines that enrol it again.
 */
export default function EnrollmentPanel({
    code,
    onHide,
}: {
    code: EnrollmentCode;
    onHide: () => void;
}) {
    return (
        <div className="mt-3 flex flex-col gap-2 rounded-md border border-accent/30 bg-accent/10 p-3">
            <span className="text-xs font-semibold uppercase tracking-wide text-accent-text">
                Код реєстрації дійсний {code.expires_in_minutes} хвилин, показується один раз
            </span>
            <span className="font-mono text-2xl font-bold tracking-widest text-ink">
                {code.enrollment_code}
            </span>
            <span className="text-sm text-ink-muted">Новий ПК — встановлення одним рядком:</span>
            <code className="overflow-x-auto rounded bg-surface-raised px-2 py-1 font-mono text-xs text-ink">
                sudo bash /tmp/prometheya-agent-install/bootstrap.sh {code.enrollment_code}
            </code>
            <span className="text-sm text-ink-muted">ПК, де агент уже встановлено:</span>
            <code className="overflow-x-auto rounded bg-surface-raised px-2 py-1 font-mono text-xs text-ink">
                sudo -u printagent prometheya-agent enroll {code.enrollment_code}
            </code>
            <code className="overflow-x-auto rounded bg-surface-raised px-2 py-1 font-mono text-xs text-ink">
                sudo systemctl enable --now prometheya-print-agent
            </code>
            <Button variant="ghost" size="sm" className="self-start" onClick={onHide}>
                Сховати код
            </Button>
        </div>
    );
}

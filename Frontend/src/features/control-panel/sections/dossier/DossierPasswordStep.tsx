import { KeyRound } from 'lucide-react';

import { Button, Modal } from '@/components/ui';

interface DossierPasswordStepProps {
    fullName: string;
    /**
     * The password the server just generated, or null when it has not been
     * asked for yet. It exists in exactly one response, so the only way back
     * to this screen is to issue a new one.
     */
    tempPassword: string | null;
    onIssue: () => void;
    isIssuing: boolean;
    onClose: () => void;
}

/**
 * The password half of a promotion.
 *
 * Its own screen rather than a section buried in the dossier, because until it
 * is done the promotion does not work: the person holds a role that signs in
 * with a password and has none.
 */
export default function DossierPasswordStep({
    fullName,
    tempPassword,
    onIssue,
    isIssuing,
    onClose,
}: DossierPasswordStepProps) {
    return (
        <Modal
            isOpen
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    <KeyRound size={16} aria-hidden="true" />
                    Пароль для входу
                </span>
            }
        >
            {tempPassword ? (
                <div className="flex flex-col gap-5">
                    <p className="text-sm leading-relaxed text-ink-muted">
                        Тимчасовий пароль для{' '}
                        <span className="font-semibold text-ink">{fullName}</span>. Продиктуйте його
                        особисто — на екрані він більше не з’явиться.
                    </p>
                    <code className="block rounded-md border border-line bg-canvas px-4 py-4 text-center font-mono text-3xl tracking-[0.3em] text-accent-text select-all">
                        {tempPassword}
                    </code>
                    <div className="rounded-lg border border-line bg-surface-raised p-4 text-sm leading-relaxed text-ink-muted">
                        <p className="mb-2 font-semibold text-ink">Що робить людина далі</p>
                        <ol className="list-decimal space-y-1 pl-5">
                            <li>Відкриває сайт і вводить свій номер телефону.</li>
                            <li>Система сама запитає пароль — вводить цей.</li>
                            <li>Прив’язує Telegram-бота — без нього вхід не завершиться.</li>
                            <li>Придумує власний пароль: цей діє лише до першого входу.</li>
                        </ol>
                    </div>
                    <Button onClick={onClose}>Готово</Button>
                </div>
            ) : (
                <div className="flex flex-col gap-5">
                    <p className="text-sm leading-relaxed text-ink-muted">
                        <span className="font-semibold text-ink">{fullName}</span> тепер входить за
                        паролем, але пароля ще не має. Без нього людина не зайде в акаунт і не
                        прив’яже Telegram — бот теж питає пароль.
                    </p>
                    <Button onClick={onIssue} isLoading={isIssuing}>
                        <KeyRound size={16} aria-hidden="true" />
                        Видати тимчасовий пароль
                    </Button>
                    <Button variant="ghost" onClick={onClose}>
                        Пізніше
                    </Button>
                </div>
            )}
        </Modal>
    );
}

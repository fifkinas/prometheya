import { Phone } from 'lucide-react';

import { Input } from '@/components/ui';

interface DossierContactsProps {
    phone: string;
    email: string;
    /** What is wrong with the phone as typed, or null. `lib/validators.ts`. */
    phoneError: string | null;
    emailError: string | null;
    /** The GET is still in flight — two empty boxes would read as an answer. */
    isLoading: boolean;
    onPhoneChange: (value: string) => void;
    onEmailChange: (value: string) => void;
    /** Ring «Телефон»: «До заповнення» named it as the blank to fill. */
    highlightPhone?: boolean;
}

/**
 * How to reach the person: the two fields the roster deliberately never carries.
 *
 * The owner opened a dossier and found no way to phone anybody (25.08.2026) —
 * the data was always there, and only the HR manager's own card ever asked for
 * it. The caller decides whether to render this at all: `register_workers` is
 * the right both the GET and the PUT behind these fields are gated on.
 */
export default function DossierContacts({
    phone,
    email,
    phoneError,
    emailError,
    isLoading,
    onPhoneChange,
    onEmailChange,
    highlightPhone = false,
}: DossierContactsProps) {
    return (
        <div className="rounded-lg border border-surface-hover bg-canvas p-4">
            <span className="overline inline-flex items-center gap-2">
                <Phone size={16} aria-hidden="true" className="shrink-0" />
                Контакти
            </span>
            <div className="mt-4 grid gap-3 border-t border-surface-hover pt-4 sm:grid-cols-2">
                <Input
                    label="Телефон"
                    type="tel"
                    inputMode="tel"
                    inputSize="sm"
                    autoComplete="off"
                    placeholder={isLoading ? 'Завантаження…' : '+380…'}
                    disabled={isLoading}
                    value={phone}
                    highlight={highlightPhone}
                    error={phoneError || undefined}
                    onChange={(e) => onPhoneChange(e.target.value)}
                />
                <Input
                    label="Ел. пошта"
                    type="email"
                    inputSize="sm"
                    autoComplete="off"
                    placeholder={isLoading ? 'Завантаження…' : 'ivan@example.com'}
                    disabled={isLoading}
                    value={email}
                    error={emailError || undefined}
                    onChange={(e) => onEmailChange(e.target.value)}
                />
            </div>
            {/* Empty is a real answer, not a gap to be filled: the contacts
                exist so a person can sign in from their own phone. */}
            <p className="mt-3 mb-0 text-xs text-ink-subtle">
                Порожньо - теж відповідь. Контакти потрібні лише для входу з власного телефона.
            </p>
        </div>
    );
}

import { useCallback, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Skeleton, TabPanel, Tabs, useToast } from '@/components/ui';
import { MyRequestsTab } from '@/features/requests/MyRequestsTab';
import { emailError, firstError, normalizePhone, phoneError } from '@/lib/validators';
import { getRoleLabel } from '@/lib/roles';
import DevicesPanel from './DevicesPanel';
import NotificationsPanel from './NotificationsPanel';
import SettingsPanel from './SettingsPanel';
import HomeLoginBlock from './HomeLoginBlock';
import TelegramLinkBlock from './TelegramLinkBlock';

/**
 * «Мій профіль» — the one screen a person opens about themselves.
 *
 * The owner, 26.08.2026, on the name, the surname and the payroll number:
 * «нужно ему не давать возможность менять». So the phone and the email are
 * fields and those three are text -- the payroll number is what the whole
 * plant knows the person by and what their cookie is signed against, and a
 * person renaming themselves at 07:00 is a person nobody can find on the
 * roster.
 *
 * That split is not enforced here. The route takes a body with two keys on it,
 * so a name has nowhere to travel — this screen simply does not offer what the
 * server would refuse. `editable` still comes down with the data and is what
 * the identity block reads, so if the rule ever moves, it moves in one place.
 *
 * The devices from 2.6 live in the second tab rather than a screen of their
 * own: «звідки я заходив» is a question about yourself, asked in the same
 * breath as «який у мене номер», and a control nobody can find is a control
 * nobody uses. «Налаштування» joined them on the same argument, and gets one
 * more of its own: this modal is already mounted in the control panel, in HR
 * and on the foreman's tablet, so a tab here is a settings screen in all three
 * at once — which is what the owner asked for on 29.08.2026. «Сповіщення»
 * («К-N17», 11.09.2026) joined on exactly that argument: what the phone in
 * somebody's pocket is allowed to do is a question about themselves, and the
 * foreman whose evening it interrupts opens this modal on a tablet.
 *
 * The door to «Розподіл персоналу» stood at the bottom of the «me» tab from
 * 09.10.2026 («И-6»). Since «И-6e» (16.10.2026) it is a section of the control
 * panel, «Розподіл», right of «Люди», for rank 5 and up — the owner's words:
 * «нужно отдельный раздел, перенеси кнопку». Nothing of the board is left here.
 *
 * «Звернення» («ЗК-2», P-180 D2, 07.12.2026) is the fifth tab on the same
 * argument: a message to management is written by a person about themselves,
 * and this modal already stands on the phone, the tablet and the panel.
 */
type Tab = 'me' | 'devices' | 'notifications' | 'settings' | 'requests';

/** A block of the «me» tab the modal opens at («СК-50»: the cabinet card's two steps). */
export type ProfileFocus = 'telegram' | 'home';

interface MyProfileModalProps {
    onClose: () => void;
    /** Scroll to this block once it is drawn; absent opens at the top, as always. */
    focus?: ProfileFocus;
}

export default function MyProfileModal({ onClose, focus }: MyProfileModalProps) {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [tab, setTab] = useState<Tab>('me');
    // Once per open: a ref callback runs again on every render, and scrolling
    // the person back while they type a password would be the modal fighting them.
    const focused = useRef(false);
    const focusRef = useCallback(
        (target: ProfileFocus) => (el: HTMLDivElement | null) => {
            if (!el || focus !== target || focused.current) return;
            focused.current = true;
            // Native and instant: no smooth scrolling anywhere (owner, 30.10.2026).
            el.scrollIntoView?.({ block: 'start' });
        },
        [focus],
    );
    // `null` means «ще не чіпали»: the field shows whatever the server last
    // answered. Seeding these from an effect would be a setState inside an
    // effect, and a half-typed number thrown away by the next refetch.
    const [phoneDraft, setPhoneDraft] = useState<string | null>(null);
    const [emailDraft, setEmailDraft] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    const { data: profile, isLoading } = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        staleTime: 0,
        gcTime: 0,
    });

    const storedPhone = profile?.phone ?? null;
    const storedEmail = profile?.email ?? null;
    const phone = phoneDraft ?? storedPhone ?? '';
    const email = emailDraft ?? storedEmail ?? '';
    // Normalised on the way out and not while typing: «066 660 00 07» is how
    // people say their own number out loud, and rewriting the box under their
    // cursor is a form fighting the person filling it in.
    const nextPhone = normalizePhone(phone) || null;
    const nextEmail = email.trim().toLowerCase() || null;
    const phoneProblem = phoneError(phone);
    const emailProblem = emailError(email);

    const canEdit = (field: string) => profile?.editable.includes(field) ?? false;
    const changed =
        !!profile && (nextPhone !== storedPhone || nextEmail !== storedEmail) && !isLoading;

    const save = useMutation({
        mutationFn: () =>
            authApi.updateProfile({
                // Spread, not `field: undefined` — the tsconfig sets
                // exactOptionalPropertyTypes, and the server tells an absent
                // key («не чіпати») from one sent as null («стерти контакт») by
                // reading pydantic's model_fields_set. Saving the email must
                // not wipe the phone.
                ...(nextPhone !== storedPhone && { phone: nextPhone }),
                ...(nextEmail !== storedEmail && { email: nextEmail }),
            }),
        onSuccess: (saved) => {
            queryClient.setQueryData(authKeys.myProfile(), saved);
            setPhoneDraft(null);
            setEmailDraft(null);
            setError(null);
            // Nothing else to invalidate, and that is worth saying: the roster
            // does not carry contacts (the server keeps them out of it), and
            // the one screen that does — the card in «Люди» — fetches them
            // with `staleTime: 0, gcTime: 0` every time it opens.
            toast.success('Контакти збережено');
            onClose();
        },
        onError: (e: Error) => setError(e.message || "Помилка з'єднання з сервером"),
    });

    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Мій профіль"
            size="lg"
            footer={
                tab === 'me' ? (
                    <Button
                        variant="success"
                        size="lg"
                        className="flex-1"
                        onClick={() => save.mutate()}
                        isLoading={save.isPending}
                        // A half-typed number is not «nothing changed», so the
                        // two are separate reasons the button is not pressable
                        // — and the field underneath says which.
                        disabled={!changed || Boolean(firstError(phoneProblem, emailProblem))}
                    >
                        Зберегти
                    </Button>
                ) : undefined
            }
        >
            <div className="flex flex-col gap-4">
                <Tabs
                    label="Мій профіль"
                    active={tab}
                    onChange={(id) => setTab(id as Tab)}
                    tabs={[
                        { id: 'me', label: 'Мої дані' },
                        { id: 'devices', label: 'Пристрої' },
                        { id: 'notifications', label: 'Сповіщення' },
                        { id: 'settings', label: 'Налаштування' },
                        { id: 'requests', label: 'Звернення' },
                    ]}
                />

                <TabPanel id="me" active={tab}>
                    {isLoading || !profile ? (
                        <Skeleton lines={5} className="h-12 w-full" />
                    ) : (
                        <div className="flex flex-col gap-4">
                            {/* Read-only, and said out loud rather than shown as
                                three disabled inputs: a greyed-out field reads
                                as «зламалось», a line of text reads as a fact.
                                The sentence under it names who to go to, because
                                «не можна» without «а до кого» is a dead end. */}
                            <dl className="m-0 grid grid-cols-1 gap-3 rounded-md border border-line bg-surface-raised p-4 sm:grid-cols-3">
                                <div className="min-w-0">
                                    <dt className="overline">Прізвище та ім'я</dt>
                                    <dd className="m-0 truncate text-sm font-semibold text-ink">
                                        {profile.full_name}
                                    </dd>
                                </div>
                                <div className="min-w-0">
                                    <dt className="overline">Табельний номер</dt>
                                    <dd className="m-0 text-sm font-semibold text-ink">
                                        № {profile.unique_code}
                                    </dd>
                                </div>
                                <div className="min-w-0">
                                    <dt className="overline">Посада</dt>
                                    {/* The server resolved it against the
                                        dictionary («Е5»), so a post the
                                        director typed reads as its Ukrainian
                                        name. No query of its own here on
                                        purpose: this modal opens on a worker's
                                        phone as well as in the panel, and
                                        /admin/specializations would answer that
                                        phone 403. The shipped map is the
                                        fallback for a server that has not sent
                                        the label. */}
                                    <dd className="m-0 truncate text-sm font-semibold text-ink">
                                        {profile.specialization_label ||
                                            getRoleLabel(profile.specialization)}
                                    </dd>
                                </div>
                            </dl>

                            <p className="m-0 text-xs text-ink-subtle">
                                Прізвище, ім'я та табельний номер змінює лише кадровик - за ними вас
                                знаходять у табелі й нарахуваннях.
                            </p>

                            {error && (
                                <div
                                    role="alert"
                                    className="rounded-md border border-danger/30 p-3 text-sm font-semibold text-danger"
                                >
                                    {error}
                                </div>
                            )}

                            <Input
                                label="Телефон"
                                type="tel"
                                inputMode="tel"
                                placeholder="+380…"
                                value={phone}
                                error={phoneProblem || undefined}
                                onChange={(e) => setPhoneDraft(e.target.value)}
                                disabled={!canEdit('phone')}
                                autoComplete="off"
                            />

                            <Input
                                label="Пошта"
                                type="email"
                                placeholder="ivan@example.com"
                                value={email}
                                error={emailProblem || undefined}
                                onChange={(e) => setEmailDraft(e.target.value)}
                                disabled={!canEdit('email')}
                                autoComplete="off"
                            />

                            <p className="m-0 text-xs text-ink-subtle">
                                Порожні телефон і пошта - теж відповідь. Контакти потрібні, щоб
                                увійти з власного телефона і щоб з вами зв'язалися.
                            </p>

                            {/* An account on a password post binds at the bot's
                                own door, with its payroll number and password. */}
                            {profile.password_login !== true && (
                                <div ref={focusRef('telegram')} data-focus="telegram">
                                    <TelegramLinkBlock
                                        bound={profile.telegram_bound === true}
                                        lostWithPhone={profile.telegram_lost_with_phone === true}
                                    />
                                </div>
                            )}
                            {/* «СК-45», D5: under the Telegram it hangs on. A
                                password post has its own door from home. */}
                            {profile.password_login !== true && (
                                <div ref={focusRef('home')} data-focus="home">
                                    <HomeLoginBlock />
                                </div>
                            )}
                        </div>
                    )}
                </TabPanel>

                <TabPanel id="devices" active={tab}>
                    <DevicesPanel />
                </TabPanel>

                <TabPanel id="notifications" active={tab}>
                    <NotificationsPanel />
                </TabPanel>

                <TabPanel id="settings" active={tab}>
                    <SettingsPanel />
                </TabPanel>

                <TabPanel id="requests" active={tab}>
                    <MyRequestsTab />
                </TabPanel>
            </div>
        </Modal>
    );
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { authKeys, foremanKeys } from '@/api/queryKeys';
import { Switch, ThemeToggle, useToast } from '@/components/ui';
import { useUiSettings } from '@/features/auth/hooks/useUiSettings';
import { stationErrorText } from '@/features/stations/stationErrors';
import { StationPinEditor } from '@/features/workplace/StationPinEditor';
import PasswordCard from './PasswordCard';

/**
 * «Налаштування» — how this person wants their own screens to look.
 *
 * The owner, 29.08.2026, asked for a settings screen reachable from the
 * foreman's panel as well as the control panel. It is a tab of «Мій профіль»
 * rather than a screen of its own precisely because that modal is already
 * mounted in all three panels — the control panel, HR and the foreman's
 * tablet — so one tab arrives everywhere at once, with nothing to keep in step.
 *
 * The two settings here are deliberately kept on different sides of the wire,
 * and the difference is stated on screen:
 *
 *   * the THEME is per browser (`localStorage`), because the office desktop in
 *     daylight and the tablet in the shop are two rooms, not two opinions;
 *   * the employment wash is per ACCOUNT, because it is a statement about what
 *     this person wants to read, and it must follow them to whichever computer
 *     they sit down at — the defect batch «Д6» has just finished removing from
 *     the payroll rates.
 */
export default function SettingsPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const settings = useUiSettings();

    const save = useMutation({
        mutationFn: (showTint: boolean) =>
            authApi.updateUiSettings({ show_employment_tint: showTint }),
        // Invariant 29: the switch follows the server's answer and not the
        // click. The session query is what every screen reads the setting
        // from, so refetching it is what actually turns the wash off on the
        // roster behind this modal.
        onSuccess: (saved) => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.session() });
            toast.success(
                saved.show_employment_tint
                    ? 'Підсвічування оформлення увімкнено'
                    : 'Підсвічування оформлення вимкнено',
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти налаштування', 6000),
    });

    // Whether this account signs in with a password at all. The same query
    // key «Мій профіль» itself reads, so opening this tab costs no request:
    // react-query serves the answer the modal already has.
    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
    });

    // «З-5b»: the digits this person types at a station. Per ACCOUNT, like the
    // wash above — and the server keeps only a hash, so there is nothing to
    // read back but whether there is one and since when.
    const pinState = useQuery({
        queryKey: authKeys.myStationPin(),
        queryFn: () => authApi.getMyStationPin(),
        retry: false,
    });
    const savePin = useMutation({
        mutationFn: (pin: string | null) => authApi.setMyStationPin(pin),
        onSuccess: (saved) => {
            queryClient.setQueryData(authKeys.myStationPin(), saved);
            toast.success(
                saved.is_set
                    ? 'Пароль для входу за столом збережено'
                    : 'Пароль для входу за столом прибрано',
            );
        },
        onError: (error) => toast.error(stationErrorText(error), 6000),
    });

    return (
        <div className="flex flex-col gap-5">
            <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                <div>
                    <h3 className="m-0 text-sm font-semibold text-ink">Тема</h3>
                    <p className="m-0 mt-0.5 text-xs text-ink-muted">
                        Зберігається в цьому браузері — на планшеті в цеху може бути інша.
                    </p>
                </div>
                <ThemeToggle className="self-start" />
            </section>

            <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                <div>
                    <h3 className="m-0 text-sm font-semibold text-ink">Екрани явки</h3>
                    <p className="m-0 mt-0.5 text-xs text-ink-muted">
                        Зберігається для вашого акаунта — так само на будь-якому комп'ютері.
                    </p>
                </div>
                <Switch
                    checked={settings.show_employment_tint}
                    disabled={save.isPending}
                    onChange={(next) => save.mutate(next)}
                    label="Підсвічувати оформлення"
                    description="Зелений фон картки — офіційно, червоний — неофіційно, жовтий — стажер. Фільтр «Оформлення» працює незалежно від цього."
                />
            </section>

            {profile.data?.password_login && <PasswordCard />}

            <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                <div>
                    <h3 className="m-0 text-sm font-semibold text-ink">
                        Пароль для входу за столом
                    </h3>
                    <p className="m-0 mt-0.5 text-xs text-ink-muted">
                        Табельний номер і ці цифри займають стіл у цеху без телефона. Цифр не бачить
                        ніхто, навіть відділ кадрів.
                    </p>
                </div>
                <StationPinEditor
                    state={pinState.data}
                    loadError={pinState.isError ? stationErrorText(pinState.error) : null}
                    editable
                    isSaving={savePin.isPending}
                    onSave={(pin, done) => savePin.mutate(pin, { onSuccess: done })}
                    onClear={() => savePin.mutate(null)}
                />
            </section>
        </div>
    );
}

import { useQuery } from '@tanstack/react-query';

import { Input } from '@/components/ui';
import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import type { BonusRow } from '@/features/control-panel/sections/batteries/cardDraft';
import { PER_UNIT, moneyInput } from '@/lib/money';

interface BonusesEditorProps {
    rows: BonusRow[];
    onChange: (next: BonusRow[]) => void;
}

/**
 * What each post earns per unit built above the norm on this battery.
 *
 * One row per post in the dictionary rather than an «add a row» list: the
 * question is «скільки платимо бригадиру за понаднормову батарею», and the set
 * of possible answers is the set of posts. An empty field is «no premium on
 * this post», which is also how one is removed — there is no second gesture to
 * keep in step with it.
 *
 * Hryvnia in, kopecks out. The column is an integer of kopecks (owner decision
 * 5) because two decimal places of a currency carried as a float is how a
 * fortnight's total ends a kopeck away from the sum of its days.
 *
 * **Nothing computes with these rows yet.** The payroll that reads them is
 * «З-7», and the section says so out loud: a field that looks like it changes
 * pay and does not is worse than no field at all.
 */
export default function BonusesEditor({ rows, onChange }: BonusesEditorProps) {
    const postsQuery = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: () => staffApi.getSpecializations(),
    });

    const posts = postsQuery.data?.posts ?? [];

    const amountOf = (code: string): string =>
        rows.find((row) => row.specialization_code === code)?.amount ?? '';

    const set = (code: string, amount: string) => {
        const rest = rows.filter((row) => row.specialization_code !== code);
        onChange(amount === '' ? rest : [...rest, { specialization_code: code, amount }]);
    };

    // A premium set on a post the dictionary has since retired. It stays on
    // screen and stays in the payload: dropping it silently is the one thing a
    // full-replacement list must never do, and the code is the only name left
    // to show it under.
    const orphans = rows.filter(
        (row) => !posts.some((post) => post.value === row.specialization_code),
    );

    return (
        <div className="flex flex-col gap-2">
            {postsQuery.isError && (
                <p className="text-sm text-danger">
                    Довідник посад не завантажився: {postsQuery.error.message}. Оновіть сторінку —
                    решта картки зберігається і без надбавок.
                </p>
            )}

            {[
                ...posts.map((post) => ({ code: post.value, label: post.label })),
                ...orphans.map((row) => ({
                    code: row.specialization_code,
                    label: `${row.specialization_code} — посади вже немає в довіднику`,
                })),
            ].map((post, index) => (
                <div key={post.code} className="flex items-end gap-3">
                    <span className="min-w-0 flex-1 truncate pb-2.5 text-sm text-ink">
                        {post.label}
                    </span>
                    <div className="w-32 shrink-0">
                        <Input
                            {...(index === 0 ? { label: PER_UNIT } : {})}
                            aria-label={`Надбавка, ${PER_UNIT}: ${post.label}`}
                            inputSize="sm"
                            type="tel"
                            inputMode="decimal"
                            value={amountOf(post.code)}
                            onChange={(e) => set(post.code, moneyInput(e.target.value))}
                        />
                    </div>
                </div>
            ))}

            <p className="text-xs text-ink-subtle">
                Поки що лише зберігається; у розрахунку зарплати ще не використовується
            </p>
        </div>
    );
}

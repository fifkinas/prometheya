import { useState } from 'react';
import { Briefcase } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Badge, Button, Card, CardHeader, Input, Switch, useToast } from '@/components/ui';
import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';

/**
 * The dictionary of assignable posts (owner decision D-5).
 *
 * The list used to live in the backend code, so adding a post for the plant
 * meant a deploy. The director manages it here: a new post becomes assignable
 * everywhere at once, and retiring one blocks NEW assignment only — the
 * workers holding it keep it, and every report keeps showing it.
 */
export default function SpecializationsPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');

    const { data: dictionary = [], isLoading } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
    });

    // The prefix covers both the dictionary view and the assignable dropdowns.
    const refresh = () =>
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });

    const createMut = useMutation({
        mutationFn: staffApi.createSpecialization,
        onSuccess: () => {
            toast.success(`Посаду «${newName.trim()}» додано`);
            setNewName('');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const retireMut = useMutation({
        mutationFn: ({ id, isRetired }: { id: number; isRetired: boolean }) =>
            staffApi.setSpecializationRetired(id, isRetired),
        onSuccess: (_res, { isRetired }) => {
            toast.success(isRetired ? 'Посаду виведено з ужитку' : 'Посаду повернуто в ужиток');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const rateMut = useMutation({
        mutationFn: ({ id, isHighRate }: { id: number; isHighRate: boolean }) =>
            staffApi.setSpecializationHighRate(id, isHighRate),
        onSuccess: (_res, { isHighRate }) => {
            toast.success(
                isHighRate
                    ? 'Посаду переведено на високу ставку'
                    : 'Посаду переведено на звичайну ставку',
            );
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = newName.trim();
        if (name.length < 2) {
            toast.error('Вкажіть назву посади');
            return;
        }
        createMut.mutate(name);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Briefcase size={16} aria-hidden="true" />
                        Довідник посад
                    </span>
                }
                subtitle="Виведена з ужитку посада лишається в людей, які її мають, — але призначити її комусь новому вже не можна."
            />

            <form onSubmit={submit} className="mb-5 flex gap-3">
                <div className="min-w-0 flex-1">
                    <Input
                        aria-label="Назва нової посади"
                        placeholder="Нова посада, напр. «Фрезерувальник»"
                        value={newName}
                        maxLength={60}
                        onChange={(e) => setNewName(e.target.value)}
                    />
                </div>
                <Button type="submit" isLoading={createMut.isPending}>
                    Додати
                </Button>
            </form>

            {isLoading ? (
                <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </div>
            ) : (
                <div className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto">
                    {dictionary.map((spec) => (
                        <div
                            key={spec.id}
                            className="flex items-center justify-between gap-3 rounded-md border border-line bg-canvas px-4 py-2.5"
                        >
                            <span
                                className={`min-w-0 flex-1 truncate font-semibold ${spec.is_retired ? 'text-ink-subtle line-through' : 'text-ink'}`}
                            >
                                {spec.label}
                            </span>
                            {/* The pay tier the salary report uses — a dictionary
                                flag, not a name match, so «Стажер паяльщик» can
                                stay on the low rate. */}
                            <Switch
                                label={
                                    <span className="whitespace-nowrap text-xs">Висока ставка</span>
                                }
                                checked={spec.is_high_rate}
                                disabled={rateMut.isPending}
                                onChange={(next) =>
                                    rateMut.mutate({ id: spec.id, isHighRate: next })
                                }
                                className="shrink-0"
                            />
                            <Badge tone={spec.is_retired ? 'warning' : 'success'} size="sm">
                                {spec.is_retired ? 'Виведена' : 'В ужитку'}
                            </Badge>
                            <Button
                                type="button"
                                variant={spec.is_retired ? 'secondary' : 'outline'}
                                size="sm"
                                disabled={retireMut.isPending}
                                onClick={() =>
                                    retireMut.mutate({ id: spec.id, isRetired: !spec.is_retired })
                                }
                            >
                                {spec.is_retired ? 'Повернути' : 'Вивести'}
                            </Button>
                        </div>
                    ))}
                </div>
            )}
        </Card>
    );
}

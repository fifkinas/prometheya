import { useState } from 'react';
import {
    Megaphone,
    Pencil,
    Play,
    Plus,
    Radio as RadioIcon,
    Sliders,
    Trash2,
    Volume2,
} from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    audioApi,
    slotAudioUrl,
    type AnnouncementSlot,
    type RadioStation,
    type SlotPayload,
    type StationPayload,
} from '@/api/audio.api';
import { audioKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Input,
    Modal,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import VoicePicker from '@/features/control-panel/sections/audio/VoicePicker';
import AudioStatusPanel from '@/features/control-panel/sections/widgets/AudioStatusPanel';
import BroadcastPanel from '@/features/control-panel/sections/widgets/BroadcastPanel';

/**
 * «Звук» — everything the shop floor hears, on one screen.
 *
 * Until 25.08.2026 none of this was in the product. The radio was an MPD
 * instance nobody could reach without SSH; the daily announcements were
 * seventeen mp3 files and a JSON schedule read by a systemd unit, and adding
 * one meant a terminal, a browser tab at ElevenLabs, and scp. The owner asked
 * for the whole errand to become a form.
 *
 * Ordered on 28.08.2026 by what somebody came here to do, urgent first:
 *
 * 1. «Разове оголошення» — say something to the whole shop, now. It lived on
 *    «Огляд» until the owner moved it here, which is where anybody looking for
 *    it would have looked: it is an announcement, and this is the screen about
 *    announcements.
 * 2. «Розклад оголошень» — the day, in the order it happens.
 * 3. «Налаштування звуку» — the voice, how loud an announcement is, and how far
 *    the radio ducks under it. Directly under the two cards whose output it
 *    governs.
 * 4. «Радіо» — what is playing and how loudly. Last of the four because it is
 *    set once and left alone. MPD stays on the server on purpose, so the music
 *    survives a deploy; the price is that the container reaches it over a port
 *    the plant's firewall may still be closing, and this card says so plainly
 *    instead of showing an empty screen.
 *
 * The speaker self-check lives at the bottom. It used to sit under
 * «Принтери», where it was the only non-printer on a screen about printers;
 * this is the screen it was always about.
 */

// ==========================================
// THE RADIO
// ==========================================

const emptyStation = (): StationPayload => ({ name: '', stream_url: '', sort_order: 0 });

function RadioCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editing, setEditing] = useState<RadioStation | null>(null);
    const [draft, setDraft] = useState<StationPayload>(emptyStation());
    /** Null until somebody drags the slider; after that it wins over the poll. */
    const [volumeDraft, setVolumeDraft] = useState<number | null>(null);

    const { data: radio, isLoading } = useQuery({
        queryKey: audioKeys.radioStatus(),
        queryFn: audioApi.getRadioStatus,
        // The radio is a device other things also touch: a watchdog on the
        // server restarts the stream every minute, and the hourly cron
        // refreshes it. A screen that only refreshed on a click would show a
        // station that stopped playing ten minutes ago.
        refetchInterval: 10_000,
    });

    // Derived, not synchronised in an effect: the slider follows the server
    // until somebody grabs it, and then it is theirs. Copying the polled value
    // into state would fight the drag every ten seconds.
    const volume = volumeDraft ?? radio?.volume ?? 0;

    const refresh = () => queryClient.invalidateQueries({ queryKey: audioKeys.radioStatus() });

    const playMutation = useMutation({
        mutationFn: (stationId: number) => audioApi.playStation(stationId),
        onSuccess: (res) => {
            toast.success(res.message);
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося перемкнути станцію'),
    });

    const volumeMutation = useMutation({
        mutationFn: (percent: number) => audioApi.setRadioVolume(percent),
        onError: (error: Error) => {
            toast.error(error.message || 'Не вдалося змінити гучність');
            // The server refused, so the slider must not keep claiming the new
            // number (invariant 29): drop back to whatever the next poll says.
            setVolumeDraft(null);
            void refresh();
        },
    });

    const saveMutation = useMutation({
        mutationFn: (payload: StationPayload) =>
            editing ? audioApi.editStation(editing.id, payload) : audioApi.addStation(payload),
        onSuccess: () => {
            toast.success(editing ? 'Станцію змінено' : 'Станцію додано');
            setModalOpen(false);
            setEditing(null);
            setDraft(emptyStation());
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти станцію'),
    });

    const deleteMutation = useMutation({
        mutationFn: (stationId: number) => audioApi.deleteStation(stationId),
        onSuccess: () => {
            toast.success('Станцію видалено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити станцію'),
    });

    const openNew = () => {
        setEditing(null);
        setDraft(emptyStation());
        setModalOpen(true);
    };

    const openEdit = (station: RadioStation) => {
        setEditing(station);
        setDraft({
            name: station.name,
            stream_url: station.stream_url,
            sort_order: station.sort_order,
        });
        setModalOpen(true);
    };

    const removeStation = async (station: RadioStation) => {
        const ok = await confirm({
            title: `Видалити «${station.name}»?`,
            message: 'Станція зникне зі списку. Якщо вона зараз грає — грати не перестане.',
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (ok) deleteMutation.mutate(station.id);
    };

    const stations = radio?.stations ?? [];
    const available = radio?.available ?? false;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <RadioIcon size={16} aria-hidden="true" />
                        Радіо
                    </span>
                }
                subtitle="Що грає в цеху цілий день"
                action={
                    <Button variant="secondary" size="sm" onClick={openNew}>
                        <Plus size={16} aria-hidden="true" />
                        Станція
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !available && (
                <p className="mb-4 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    {radio?.reason ??
                        'Радіосервер недоступний — станцію не перемкнути з панелі. Оголошення це не зачіпає.'}
                </p>
            )}

            {!isLoading && available && (
                <div className="mb-5">
                    <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                        <span className="text-ink-muted">Гучність радіо</span>
                        <span className="font-semibold text-ink">{volume}%</span>
                        {radio?.now_playing && (
                            <span className="min-w-0 truncate text-ink-subtle">
                                зараз: {radio.now_playing}
                            </span>
                        )}
                    </div>
                    <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={volume}
                        aria-label="Гучність радіо"
                        className="w-full accent-accent"
                        onChange={(e) => setVolumeDraft(Number(e.target.value))}
                        // Committed when the handle is let go, not on every
                        // pixel: MPD would otherwise get twenty commands per
                        // drag, over a link that is three seconds from being
                        // declared dead.
                        onPointerUp={() => volumeMutation.mutate(volume)}
                        onKeyUp={() => volumeMutation.mutate(volume)}
                        disabled={volumeMutation.isPending}
                    />
                </div>
            )}

            <ul className="flex list-none flex-col gap-2 p-0">
                {stations.map((station) => {
                    const onAir = available && radio?.station_id === station.id;
                    return (
                        <li
                            key={station.id}
                            className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3"
                        >
                            <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2">
                                    <span className="truncate font-semibold text-ink">
                                        {station.name}
                                    </span>
                                    {onAir && <Badge tone="success">В ефірі</Badge>}
                                </div>
                                <div className="truncate text-sm text-ink-subtle">
                                    {station.stream_url}
                                </div>
                            </div>
                            <div className="flex shrink-0 gap-2">
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={!available || onAir || playMutation.isPending}
                                    onClick={() => playMutation.mutate(station.id)}
                                >
                                    <Play size={16} aria-hidden="true" />
                                    Грати
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Змінити «${station.name}»`}
                                    onClick={() => openEdit(station)}
                                >
                                    <Pencil size={16} aria-hidden="true" />
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Видалити «${station.name}»`}
                                    onClick={() => void removeStation(station)}
                                >
                                    <Trash2 size={16} aria-hidden="true" />
                                </Button>
                            </div>
                        </li>
                    );
                })}
            </ul>

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editing ? `Станція «${editing.name}»` : 'Нова станція'}
                size="md"
            >
                <div className="flex flex-col gap-4">
                    <Input
                        label="Назва"
                        value={draft.name}
                        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                        placeholder="Radio ROKS"
                    />
                    <Input
                        label="Адреса потоку"
                        value={draft.stream_url}
                        onChange={(e) => setDraft({ ...draft, stream_url: e.target.value })}
                        placeholder="http://online.radioroks.ua/RadioROKS_HD"
                        hint="Пряме посилання на потік, а не на сторінку радіостанції."
                    />
                    <div className="flex justify-end gap-2">
                        <Button variant="ghost" onClick={() => setModalOpen(false)}>
                            Скасувати
                        </Button>
                        <Button
                            onClick={() => saveMutation.mutate(draft)}
                            isLoading={saveMutation.isPending}
                            disabled={!draft.name.trim() || !draft.stream_url.trim()}
                        >
                            Зберегти
                        </Button>
                    </div>
                </div>
            </Modal>
        </Card>
    );
}

// ==========================================
// THE ANNOUNCEMENTS
// ==========================================

const emptySlot = (): SlotPayload => ({
    time: '10:20',
    text: '',
    enabled: false,
    chime: false,
    gain: null,
});

/** The bounds of ck_announcement_slots_gain, refused here before the wire. */
const gainOutOfRange = (gain: number | null) => gain !== null && (gain < 100 || gain > 300);

/** What the badge beside a slot says, and why. */
function slotBadge(slot: AnnouncementSlot) {
    if (!slot.has_audio) return <Badge tone="warning">Немає запису</Badge>;
    if (slot.stale) return <Badge tone="warning">Запис застарів</Badge>;
    return <Badge tone="success">Озвучено</Badge>;
}

function ScheduleCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editingId, setEditingId] = useState<number | null>(null);
    const [draft, setDraft] = useState<SlotPayload>(emptySlot());
    /** Which row has a button spinning, so one slot's wait does not disable the rest. */
    const [busyId, setBusyId] = useState<number | null>(null);

    const { data: slots = [], isLoading } = useQuery({
        queryKey: audioKeys.slots(),
        queryFn: audioApi.getSlots,
    });

    // Shared with SettingsCard below (same key, one request): the editor's
    // loudness slider parks at the plant-wide number while the slot has none
    // of its own, so «як загальна» is a position, not a mystery.
    const { data: settings } = useQuery({
        queryKey: audioKeys.settings(),
        queryFn: audioApi.getSettings,
    });
    const globalGain = settings?.announce_gain ?? 250;

    const refresh = () => queryClient.invalidateQueries({ queryKey: audioKeys.slots() });

    const saveMutation = useMutation({
        mutationFn: (payload: SlotPayload) =>
            editingId === null ? audioApi.addSlot(payload) : audioApi.editSlot(editingId, payload),
        onSuccess: (saved) => {
            // The words are saved either way; the recording is the part that
            // may have failed, and saying so is the whole difference between
            // «збережено» and a slot that will be silent at 10:20.
            if (saved.warning) toast.warning(saved.warning, 10000);
            else toast.success('Оголошення збережено');
            setModalOpen(false);
            setEditingId(null);
            setDraft(emptySlot());
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти оголошення'),
    });

    const toggleMutation = useMutation({
        // The PUT replaces the whole row, so the toggle sends the slot back
        // whole — a payload without `gain` is how a chosen loudness silently
        // went back to «як загальна».
        mutationFn: ({ slot, enabled }: { slot: AnnouncementSlot; enabled: boolean }) =>
            audioApi.editSlot(slot.id, {
                time: slot.time,
                text: slot.text,
                enabled,
                chime: slot.chime,
                gain: slot.gain,
            }),
        onSettled: () => setBusyId(null),
        onSuccess: () => void refresh(),
        onError: (error: Error) => {
            toast.error(error.message || 'Не вдалося змінити оголошення');
            void refresh();
        },
    });

    const voiceMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.voiceSlot(slotId),
        onSettled: () => setBusyId(null),
        onSuccess: () => {
            toast.success('Оголошення озвучено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося озвучити', 10000),
    });

    const playMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.playSlot(slotId),
        onSettled: () => setBusyId(null),
        onSuccess: (res) => toast.success(res.message),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося відтворити', 10000),
    });

    const deleteMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.deleteSlot(slotId),
        onSuccess: () => {
            toast.success('Оголошення видалено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити'),
    });

    const openNew = () => {
        setEditingId(null);
        setDraft(emptySlot());
        setModalOpen(true);
    };

    const openEdit = (slot: AnnouncementSlot) => {
        setEditingId(slot.id);
        setDraft({
            time: slot.time,
            text: slot.text,
            enabled: slot.enabled,
            chime: slot.chime,
            gain: slot.gain,
        });
        setModalOpen(true);
    };

    /** Listen here, at this desk — not in the workshop. */
    const preview = (slot: AnnouncementSlot) => {
        const player = new Audio(slotAudioUrl(slot.id));
        player.play().catch(() => toast.error('Браузер не зміг відтворити запис'));
    };

    const removeSlot = async (slot: AnnouncementSlot) => {
        const ok = await confirm({
            title: `Видалити оголошення о ${slot.time}?`,
            message: slot.text,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (ok) deleteMutation.mutate(slot.id);
    };

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Megaphone size={16} aria-hidden="true" />
                        Розклад оголошень
                    </span>
                }
                subtitle="Що і о котрій говорить гучномовець"
                action={
                    <Button variant="secondary" size="sm" onClick={openNew}>
                        <Plus size={16} aria-hidden="true" />
                        Оголошення
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={5} />}

            {!isLoading && slots.length === 0 && (
                <p className="text-sm text-ink-muted">
                    Розклад порожній. Додайте час і текст — і о цій годині цех це почує.
                </p>
            )}

            <ul className="flex list-none flex-col gap-2 p-0">
                {slots.map((slot) => (
                    <li
                        key={slot.id}
                        className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg border border-line bg-surface-raised px-4 py-3"
                    >
                        <span className="w-14 shrink-0 font-mono text-lg font-semibold text-ink tabular-nums">
                            {slot.time}
                        </span>

                        <div className="min-w-0 flex-1">
                            <div className="truncate text-sm text-ink">{slot.text}</div>
                            <div className="mt-1 flex flex-wrap items-center gap-2">
                                {slotBadge(slot)}
                                {slot.chime && <Badge tone="neutral">З гонгом</Badge>}
                                {/* Only when the slot overrides the plant-wide
                                    loudness — a badge on all seventeen rows
                                    would say nothing. */}
                                {slot.gain !== null && (
                                    <Badge tone="neutral">Гучність {slot.gain}%</Badge>
                                )}
                            </div>
                        </div>

                        <Switch
                            checked={slot.enabled}
                            disabled={busyId === slot.id}
                            label="Увімкнено"
                            onChange={(enabled) => {
                                setBusyId(slot.id);
                                toggleMutation.mutate({ slot, enabled });
                            }}
                        />

                        <div className="flex shrink-0 flex-wrap gap-2">
                            {(!slot.has_audio || slot.stale) && (
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    isLoading={busyId === slot.id && voiceMutation.isPending}
                                    onClick={() => {
                                        setBusyId(slot.id);
                                        voiceMutation.mutate(slot.id);
                                    }}
                                >
                                    Озвучити
                                </Button>
                            )}
                            <Button
                                variant="ghost"
                                size="icon"
                                aria-label={`Прослухати оголошення о ${slot.time}`}
                                disabled={!slot.has_audio}
                                onClick={() => preview(slot)}
                            >
                                <Play size={16} aria-hidden="true" />
                            </Button>
                            <Button
                                variant="ghost"
                                size="sm"
                                disabled={!slot.has_audio}
                                isLoading={busyId === slot.id && playMutation.isPending}
                                onClick={() => {
                                    setBusyId(slot.id);
                                    playMutation.mutate(slot.id);
                                }}
                            >
                                <Volume2 size={16} aria-hidden="true" />У цех
                            </Button>
                            <Button
                                variant="ghost"
                                size="icon"
                                aria-label={`Змінити оголошення о ${slot.time}`}
                                onClick={() => openEdit(slot)}
                            >
                                <Pencil size={16} aria-hidden="true" />
                            </Button>
                            <Button
                                variant="ghost"
                                size="icon"
                                aria-label={`Видалити оголошення о ${slot.time}`}
                                onClick={() => void removeSlot(slot)}
                            >
                                <Trash2 size={16} aria-hidden="true" />
                            </Button>
                        </div>
                    </li>
                ))}
            </ul>

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editingId === null ? 'Нове оголошення' : 'Оголошення'}
                size="md"
            >
                <div className="flex flex-col gap-4">
                    <Input
                        label="Час"
                        type="time"
                        value={draft.time}
                        onChange={(e) => setDraft({ ...draft, time: e.target.value })}
                    />
                    <div>
                        <label
                            htmlFor="slot-text"
                            className="mb-2 block text-sm font-medium text-ink"
                        >
                            Текст
                        </label>
                        <textarea
                            id="slot-text"
                            className="h-28 w-full resize-none rounded-lg border border-line bg-surface-raised/50 px-5 py-4 text-base text-ink outline-none transition-colors focus:border-accent"
                            placeholder="Увага! Перерва п'ять хвилин."
                            value={draft.text}
                            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
                        />
                        <p className="mt-2 text-sm text-ink-subtle">
                            Саме ці слова синтезатор і промовить. Зміна тексту — це новий запис, він
                            робиться одразу після збереження.
                        </p>
                    </div>
                    <div>
                        <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                            <span className="font-medium text-ink">Гучність цього оголошення</span>
                            <span className="font-semibold text-ink">
                                {draft.gain === null
                                    ? `як загальна — ${globalGain}%`
                                    : `${draft.gain}%`}
                            </span>
                        </div>
                        <input
                            type="range"
                            min={100}
                            max={300}
                            step={10}
                            value={draft.gain ?? globalGain}
                            aria-label="Гучність цього оголошення"
                            className="w-full accent-accent"
                            onChange={(e) => setDraft({ ...draft, gain: Number(e.target.value) })}
                        />
                        <div className="mt-2 flex items-center gap-2">
                            {/* The owner asked (28.08.2026) to type the
                                percentage as digits. The field and the slider
                                are the same value; emptying the field hands
                                the slot back to the plant-wide setting. */}
                            <div className="w-32">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={100}
                                    max={300}
                                    aria-label="Гучність цього оголошення у відсотках"
                                    placeholder="як загальна"
                                    value={draft.gain ?? ''}
                                    error={
                                        gainOutOfRange(draft.gain) ? 'Від 100 до 300' : undefined
                                    }
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            gain:
                                                e.target.value === ''
                                                    ? null
                                                    : Number(e.target.value),
                                        })
                                    }
                                />
                            </div>
                            {draft.gain !== null && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setDraft({ ...draft, gain: null })}
                                >
                                    Як загальна
                                </Button>
                            )}
                        </div>
                        <p className="mt-2 text-sm text-ink-subtle">
                            Порожнє поле — оголошення звучить на загальній гучності й далі йтиме за
                            нею, коли її змінять.
                        </p>
                    </div>
                    <Switch
                        checked={draft.chime}
                        onChange={(chime) => setDraft({ ...draft, chime })}
                        label="Гонг перед оголошенням"
                        description="Коротка мелодія, щоб цех підняв голову."
                    />
                    <Switch
                        checked={draft.enabled}
                        onChange={(enabled) => setDraft({ ...draft, enabled })}
                        label="Увімкнено"
                        description="Вимкнене оголошення зберігається, але не звучить."
                    />
                    <div className="flex justify-end gap-2">
                        <Button variant="ghost" onClick={() => setModalOpen(false)}>
                            Скасувати
                        </Button>
                        <Button
                            onClick={() => saveMutation.mutate(draft)}
                            isLoading={saveMutation.isPending}
                            disabled={
                                !draft.text.trim() || !draft.time || gainOutOfRange(draft.gain)
                            }
                        >
                            Зберегти
                        </Button>
                    </div>
                </div>
            </Modal>
        </Card>
    );
}

// ==========================================
// SETTINGS
// ==========================================

function SettingsCard() {
    const toast = useToast();
    const queryClient = useQueryClient();

    // `undefined` means untouched, which is not the same as «no voice chosen»
    // — that is a legitimate saved value, and null is what carries it.
    const [voiceDraft, setVoiceDraft] = useState<string | null | undefined>(undefined);
    const [duckDraft, setDuckDraft] = useState<number | null>(null);
    const [gainDraft, setGainDraft] = useState<number | null>(null);

    const { data: settings, isLoading } = useQuery({
        queryKey: audioKeys.settings(),
        queryFn: audioApi.getSettings,
    });

    const configured = settings?.elevenlabs_configured ?? false;

    const { data: voices = [] } = useQuery({
        queryKey: audioKeys.voices(),
        queryFn: audioApi.getVoices,
        // An outbound call to ElevenLabs. Pointless without a key, and the
        // list of voices on an account does not change during an afternoon.
        enabled: configured,
        staleTime: 1000 * 60 * 30,
    });

    const voiceId = voiceDraft === undefined ? (settings?.voice_id ?? null) : voiceDraft;
    const duckPercent = duckDraft ?? settings?.duck_percent ?? 10;
    const announceGain = gainDraft ?? settings?.announce_gain ?? 250;

    /**
     * All three settings go over one PUT, so every save states all three.
     *
     * `done` is what the toast says. Picking a voice saves it on the spot —
     * the row paints a tick the moment it is tapped, and for as long as the
     * only way to keep it was a «Зберегти» button below the ducking slider,
     * that tick was a lie: the choice died on the next reload, and on merely
     * leaving the tab, because an inactive `TabPanel` is unmounted (owner,
     * 28.08.2026). The sliders keep the button — a range input fires on every
     * pixel of the drag, and each one of those would be a PUT and a journal
     * line.
     */
    const saveMutation = useMutation({
        mutationFn: (vars: { voice: string | null; duck: number; gain: number; done: string }) =>
            audioApi.updateSettings(vars.voice, vars.duck, vars.gain),
        onSuccess: (_data, vars) => {
            toast.success(vars.done);
            void queryClient.invalidateQueries({ queryKey: audioKeys.settings() });
            // A new house voice does not re-record anything — seventeen slots
            // is seventeen paid calls — but it does change which recordings
            // are out of date, and that badge is on the card above.
            void queryClient.invalidateQueries({ queryKey: audioKeys.slots() });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти'),
    });

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Sliders size={16} aria-hidden="true" />
                        Налаштування звуку
                    </span>
                }
                subtitle="Голос оголошень, наскільки вони гучні й наскільки тихішає радіо під ними"
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !configured && (
                <p className="mb-4 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Синтез мовлення не налаштовано: на сервері немає ключа ElevenLabs. Оголошення
                    поки звучатимуть простішим голосом.
                </p>
            )}

            {!isLoading && (
                <div className="flex flex-col gap-5">
                    <VoicePicker
                        voices={voices}
                        value={voiceId}
                        disabled={!configured}
                        onChange={(id) => {
                            setVoiceDraft(id);
                            saveMutation.mutate({
                                voice: id,
                                duck: duckPercent,
                                gain: announceGain,
                                done: 'Голос оголошень збережено',
                            });
                        }}
                    />

                    <div>
                        <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
                            <span className="font-medium text-ink">Гучність оголошень</span>
                            {/* The slider and the field are the same value —
                                the owner asked to type the percent as digits
                                (28.08.2026), and a range input alone cannot
                                land on 137. */}
                            <div className="w-24">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={100}
                                    max={300}
                                    aria-label="Гучність оголошень у відсотках"
                                    value={announceGain}
                                    error={
                                        gainOutOfRange(announceGain) ? 'Від 100 до 300' : undefined
                                    }
                                    onChange={(e) => setGainDraft(Number(e.target.value))}
                                />
                            </div>
                            <span className="text-ink-muted">%</span>
                        </div>
                        <input
                            type="range"
                            min={100}
                            max={300}
                            step={10}
                            value={announceGain}
                            aria-label="Гучність оголошень"
                            className="w-full accent-accent"
                            onChange={(e) => setGainDraft(Number(e.target.value))}
                        />
                        {/* The honest version of «louder». The recordings are
                            already normalised to −14 LUFS with a peak at
                            −1.5 dBTP, so almost everything above unity is the
                            limiter holding the tops down rather than the
                            announcement genuinely gaining headroom — which is
                            audible as a flatter, harder voice, and is the
                            trade the person moving this slider is making. */}
                        <p className="mt-2 text-sm text-ink-subtle">
                            Наскільки гучніше за сам запис лунає оголошення. 100% — як записано,
                            250% — заводське значення. Вище ≈120% починає працювати обмежувач: голос
                            стає гучнішим, але пласкішим.
                        </p>
                    </div>

                    <div>
                        <div className="mb-2 flex items-baseline gap-3 text-sm">
                            <span className="font-medium text-ink">Приглушення радіо</span>
                            <span className="font-semibold text-ink">{duckPercent}%</span>
                        </div>
                        <input
                            type="range"
                            min={0}
                            max={50}
                            step={5}
                            value={duckPercent}
                            aria-label="Приглушення радіо"
                            className="w-full accent-accent"
                            onChange={(e) => setDuckDraft(Number(e.target.value))}
                        />
                        <p className="mt-2 text-sm text-ink-subtle">
                            Наскільки тихішає радіо, поки звучить оголошення. 10% — і музику ще
                            чути, і слова розбірливі. Вище 50% оголошення знову потоне в музиці.
                        </p>
                    </div>

                    <div className="flex justify-end">
                        <Button
                            onClick={() =>
                                saveMutation.mutate({
                                    voice: voiceId,
                                    duck: duckPercent,
                                    gain: announceGain,
                                    done: 'Гучність оголошень і приглушення радіо збережено',
                                })
                            }
                            isLoading={saveMutation.isPending}
                            disabled={gainOutOfRange(announceGain)}
                        >
                            Зберегти гучність
                        </Button>
                    </div>
                </div>
            )}
        </Card>
    );
}

export default function AudioTab() {
    return (
        <div className="flex flex-col gap-6">
            <BroadcastPanel />
            <ScheduleCard />
            <SettingsCard />
            <RadioCard />
            <AudioStatusPanel />
        </div>
    );
}

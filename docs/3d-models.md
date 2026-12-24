# 3D models

Read this before exporting a battery out of CAD, before running `scripts/model-pipeline/prepare.sh` or `prepare.cmd`, and before touching `services/catalog_media_service.py`, `core/glb.py`, `core/battery_layers.py`, `core/material_looks.py` or the `catalog_media` table. Photographs go onto the same cards through the same upload and need none of what follows: a JPEG off a phone is handed over unprepared and the server does the rest.

Everything measured below was measured on 05.09.2026, on the owner's own export `6S3P_50S_STR.glb`. No model is committed to this repository, so those numbers are the only reference there is.

## What to export from CAD: the assembled pack, and nothing beside it

Export **the assembled pack only**. Not the drawing, not the exploded view, and above all not the flat preparation layout that lies beside the pack in the CAD scene.

That layout is what the owner's first export carried, and it is not a cosmetic problem. It stretched the scene bounding box to thirteen times the battery's own width, so a viewer that framed the scene — which is what every viewer does by default — drew the battery at about a third of its size in the middle of an empty field. The server now measures it and refuses: a scene whose box is more than four times the box of the cells is an export somebody made by mistake, and it is refused rather than framed around, because `catalog_media.frame_box` exists to survive a *little* of this and not to rescue a file where the layout dominates.

If the exporter can export a selection, select the pack and export that. If it cannot, go through Blender:

1. Import the `.glb`.
2. Delete the layout objects. What is left in the outliner must be the pack and nothing else.
3. Export glTF 2.0 with **Limit to Selected Objects** on, **Custom Properties** on, **+Y Up** on, and **Draco compression off**.

Custom Properties matters more than it looks: it is what carries `extras` through, and `extras` is where the server writes the layer code that the checkboxes read. Draco off matters for a reason that has nothing to do with size — see «When the model renders blank» below.

## Keep every part a named group

Do not explode the assembly, do not flatten the hierarchy, and do not let the exporter merge parts into one mesh to save a draw call.

The layer switches in the panel are not built by guessing at geometry. `core/battery_layers.py` walks up from each mesh to the first ancestor whose name is not the exporter's own `Geom3D` wrapper, and looks that name up in a table of the CAD's part names. On the owner's export that resolved 286 of 286 mesh nodes on the source and all 245 on the optimised pack, and nothing else was needed. A flattened export has no such ancestor; since «Ж-2c» it is accepted, its bodies placed by material where the material names one and the rest shown in «Інше».

A name that is not in `PART_LAYERS` and does not start with `Kvadrat_` is no longer a refused upload («Ж-2c», 28.10.2026): it is placed by a family word in it (`Cell`, `Strip`, `tape`, `Shell`, …) or, failing that, shown in the layer «Інше» and listed in the upload warning. Naming the part well in CAD is still the repair — it moves the part out of «Інше» onto its real checkbox. See «Ж-2c» under «The layers».

## The pipeline

```
scripts/model-pipeline/prepare.sh  6S3P_50S_STR.glb 6s3p.glb
scripts\model-pipeline\prepare.cmd 6S3P_50S_STR.glb 6s3p.glb
```

Eight passes, one of them conditional, in this order, through `npx -y @gltf-transform/cli@4.5.0`, which installs nothing permanently. The server runs the same chain, pinned to the same version — «The server pipeline» below:

```
metalrough -> dedup -> prune -> weld -> [simplify --ratio R --error 0.001] -> resize --width 512 --height 512 -> webp --quality 80 -> quantize
```

`simplify` runs only on an export over the viewer's 500 000 triangles («Р-25d»), with `R = round(450 000 / N, 3)` — ten per cent under the ceiling, since the simplifier lands near its target, not on it. `--error` is a fraction of the mesh radius and the simplifier stops there before it reaches the ratio, so a dense, flat mesh comes out under the ceiling and a curved one may not. The worker then retries once from the original with `R × 0.8` and `--error 0.01`; a second miss is a refusal. The script takes N and R from `scripts/check_model.py --simplify-ratio`, the same function the worker calls. `weld` moved ahead of the texture passes for it — the CLI's own help says to weld before simplifying, and the geometry pass and the image passes touch disjoint data, so a model that is not simplified comes out the same.

What it does to the owner's export:

| | Before | After |
|---|---|---|
| On disk | 145,808,700 bytes | 4,605,292 bytes |
| Over the wire (gzip) | — | 1,972,050 bytes |
| Texture VRAM | 874.6 MiB | 45.3 MiB |
| Mesh nodes | 245 | 245 |
| CAD part names | 19 | 19 |

The VRAM row is the one that decides whether the model opens on a shop-floor phone at all; 874.6 MiB is not a budget any phone has. The two rows that do not move are the point of doing this by hand: every shortcut in the tooling that gets the first three rows also takes the last two.

**512 versus 1024 textures measured 66.09 dB PSNR** — two differing pixels in 662,400. The picture is the same picture, and it costs a quarter of the memory.

**Never run `optimize` bare.** Measured 113 MB against the 4.6 MB the chain above produces from the same input. It is not a faster way to the same file.

**Never run `instance`, `join`, `flatten` or `palette`.** `instance` deletes the node names the checkboxes stand on, and it does so to save 17 KB. `join` and `flatten` lose the same names on a larger scale. `palette` merges the materials, which takes `Nickel`, `Welding point` and `solder` with it and leaves `core/material_looks.py` nothing to key the metal correction on.

**The order is not a preference.** `metalrough` is first because every later pass then works on the material set the browser will actually see. `dedup` precedes the texture work so a map several parts share is re-encoded once rather than once per copy. And `resize` resizes PNG and JPEG textures — that is what the tool documents — so it must run before `webp`: reversed, it finds nothing it recognises, reports success, and ships 1024s.

`quantize` is kept and is safe on both sides. `KHR_mesh_quantization` moves the dequantisation scale into the node transform, and both readers compose transforms: `core/glb.py` gets the real per-node bounding boxes back, and three.js gets the right geometry. It is a transform, not a decoder, which is what separates it from Draco.

## Checking a file before uploading it

```
python scripts/check_model.py 6s3p.glb --owner battery
```

This runs the same validator the upload runs, on your own machine, and prints either the Ukrainian sentence the panel would show or the accepted report — sizes, triangles, mesh nodes, textures, extensions, how many materials the metal correction rewrote, and the layer manifest with a node count per layer. Exit code 0 accepted, 2 refused, 1 the file could not be read.

It is also the closest thing to a model-budget gate this repository has. No model is committed here, so CI cannot check one; the thresholds are pinned by the pytest suite over synthetic files, and this script is what a person runs by hand against a real one.

## Every refusal

In the order `services/catalog_media_service.py` applies them. All but the last are asked of every model; the scene ratio only of a battery, because only a battery has cells to frame. Since «Ж-2c» (28.10.2026) no part name is a refusal: the three naming refusals — the flattened export, the unknown name, the nameless body — are gone, and such parts land in «Інше» with a warning (the last row). Refusals are only for real breakage: not a GLB, nothing to draw, the size and budget rules, the layout beside the pack.

The sentence in the first column is what the director reads, word for word. `…` is where the file's own names or numbers go.

| The refusal | What was measured | What to do |
|---|---|---|
| «Файл більший за 6 МБ (… МБ). Пропустіть модель через конвеєр: resize 512 → webp → weld → quantize» | The uploaded byte count against 6 MiB. The optimised pack is 4,605,292 bytes, so the ceiling is not tight — a file over it has not been through the pipeline at all. | Run `prepare.sh`. If the result is still over, the export carries more than the pack. |
| «Файл не є .glb (двійковим glTF 2.0). Експортуйте як .glb — не .gltf з папкою і не .obj» | The container header, and anything the parser hits later — an accessor index past the end of its array, a `children` entry that is a string. One sentence for all of them, because the repair is the same one. | Export binary glTF 2.0. A `.gltf` with a folder of `.bin` and `.png` beside it is not this. |
| «Модель посилається на зовнішні файли: … . Експортуйте .glb із вбудованими текстурами» | Buffer and image URIs that point outside the container. | The same repair as above, and it is worth knowing they are different faults: this file parses, and would arrive in the browser as a model that never finishes loading. |
| «Модель потребує розширення, яке браузер не завантажить: … . Вимкніть стиснення Draco, meshopt і KTX2 при експорті» | `extensionsRequired` against the list the viewer's `GLTFLoader` reads with no decoder of its own. | Re-export with compression off, then `prepare.sh`. This is the CSP guard — see «When the model renders blank». |
| «Модель ще використовує KHR_materials_pbrSpecularGlossiness — увесь метал буде матовим. Виконайте gltf-transform metalrough» | The extension is declared. three.js dropped spec/gloss in r147: the model loads, logs nothing, and draws every metal flat matte. | It is the pipeline's first pass. Told «вимкніть Draco» instead, a person would go looking for a compression setting that is already off, which is why this has its own sentence. |
| «Текстури більші за 512×512: … шт., найбільша …×… . Виконайте gltf-transform resize --width 512 --height 512» | Every image decoded from the container, by dimension. 512 is what buys 45.3 MiB of VRAM against the plain export's 874.6 MiB. | `prepare.sh` — but check the order if you are running the passes by hand: `resize` handles PNG and JPEG, so it must run before `webp`. |
| «Модель завелика навіть для спрощення на сервері: N трикутників, стеля 4 000 000 — спростіть деталі в CAD» | The triangle count over every mesh node, read from the JSON chunk at the door (`MAX_TRIANGLES_UPLOAD`). 4 000 000 is the largest of the three measured candidates (2, 3, 4 million): the whole chain on a 4 M-triangle model took 16 s on two cores with a 1.4 GiB peak, against a 15-minute pass limit and 3 GB. | Reduce the parts in CAD; the server will not try. |
| «Сервер спростив модель до N трикутників, але стеля 500 000 — спростіть деталі в CAD» | The worker's count of its own result after both `simplify` attempts (`MAX_TRIANGLES`, the viewer's ceiling). 500 000 and not 300 000 because an 8S4P pack is about 400 000. Between the two ceilings an upload is not refused: the queue says «Модель важка: N трикутників — сервер спростить її до 500 000; картка оновиться за кілька хвилин». | Reduce the curved parts in CAD — they are what the error bound keeps. |
| «Забагато вузлів у дереві моделі: …, дозволено 5 000. Експортуйте лише зібраний пакет» | Every node, not only those carrying a mesh («Р-25e»): wrappers and groups are not bounded by the mesh ceiling, and the classifier passes over all of them. The owner's second export has 1 031 nodes for 604 meshes. | Export the pack alone. |
| «У файлі немає жодної деталі з геометрією — експортуйте модель із CAD ще раз» | Mesh nodes, at the door and on every model («Ж-2c»): a .glb with none loads and draws an empty box. | Re-export; the CAD exported the tree without its bodies. |
| «Забагато деталей: … вузлів, дозволено 1 500» | The mesh node count. 1 500 is six times the 245 the reference pack carries; past that the file is not a battery, it is a scene. | Export the pack alone. Nothing in the pipeline reduces node count, and nothing should. |
| «Сцена в … разів ширша за блок комірок — поруч експортовано розкладку. Експортуйте лише зібраний пакет» | The scene's longest edge over the cell block's, against 4. The owner's first export measured 13; a legitimate pack whose power leads run off to one side is about 2. | Delete the flat preparation layout and export the pack alone — the Blender path at the top of this document. |
| Not a refusal — the upload answer's `warning`: «Модель прийнято; N деталей без групи показано в шарі «Інше»: a, b, c…» | Parts of a battery that neither the exact table, nor a family word, nor (for a nameless body) a material placed. N is the number of distinct names listed; a nameless body is listed as «без назви (its materials)». Up to eight are printed and the rest counted, as the old refusal did. The same sentence is on a ready job in the queue, before «Підтвердити». | Nothing is required — the model is on the card. To sort the parts, name them in CAD or on the tuning screen («Names, layers and views as data» below). |

`python scripts/check_model.py` prints exactly these sentences, and the warning under the accepted report, so a file can be argued with before a director ever sees it.

## The server pipeline («Р-25»)

Since 04.10.2026 a model does not have to pass through a PC first. The card's «Медіа» panel has two doors, and which one a file takes is decided by its size alone:

- **Up to 6 MiB** — the door it always was: `POST /api/v1/catalog/{battery|cell|material}/{id}/model3d`, the validator above, stored at once, on the tables the same minute. Nothing about it changed; the 6 MB row of «Every refusal» is its sentence.
- **Over 6 MiB, up to 500 MiB** — `PUT …/{id}/model3d/pending` with the raw `.glb` as the body. No multipart, so no temporary copy lands before the route sees a byte; the body streams into the spool, through nginx with request buffering off (`Frontend/nginx-ssl.conf`, location 2b). The floor keeps seeing the confirmed model until somebody presses «Підтвердити — показувати на столах»; a card with no model yet shows none until then.

**What the big door refuses at upload, not five minutes later.** Before a job is queued, the API reads the file's 12-byte header and its JSON chunk — never the binary (`core/glb.read_glb_json`, the chunk capped at 32 MiB) — and asks the questions of «Every refusal» the seven passes cannot change the answer to: external URIs, required extensions, triangles, mesh nodes (none, or too many). The part names are not asked since «Ж-2c» — an unknown part is not a refusal. The sentences are the table's, answered in seconds. Triangles are counted here, not in the worker, because the count decides the chain: the door's number goes into the job's report (`precheck.triangles`), the worker picks the conditional pass from it without re-reading a 500 MB file, and an upload past 4 000 000 is turned away before it waits in a queue for a refusal. The small door answers a model over 500 000 with the code `model_needs_simplify`, and the panel re-sends the file through this door instead of showing the sentence. The texture rule needs the decoded images, so it is the worker's. Refused at the door as well: a body past 500 MiB (by `Content-Length` before the first byte, and counted while it streams), a spool already holding 8 GiB, a fourth upload inside ten minutes from one person. A second upload to a card that already has a job replaces it — the uploader who sends again has fixed something.

**The worker.** `model_worker` is the bot's twin: the backend image, its own compose service, `python -m services.model_worker`. The image carries node 24 and `@gltf-transform/cli@4.5.0`, installed at build in a stage of their own (`Backend/Dockerfile`) — the version `prepare.sh` pins, named once in `core/model_passes.CLI_VERSION`. Nothing is downloaded on the plant, and `gltf-transform --version` in the build fails the image if the copied binary or its sharp module cannot load. Every five seconds it claims the oldest queued job (`FOR UPDATE SKIP LOCKED`), runs the passes of «The pipeline» — seven, or eight with `simplify` over 500 000 triangles — as one subprocess each under `nice -n 10` — the argv is `core/model_passes.passes_for`, and `tests/test_model_passes.py` holds it equal to `prepare.sh` word for word, the conditional line included — then counts the result's triangles and, over 500 000, runs the chain once more from the original with the retry's ratio and error, then the server's own validator on the result, with the stored cap raised from 6 to 16 MiB (the owner's answer of 03.10.2026), and keeps the gzip in the job row.

| State | The panel says | What moves it on |
|---|---|---|
| queued | «У черзі з HH:MM: файл, N МБ», and «Обробник моделей не на зв'язку — завдання чекає; скажіть програмісту» while the worker's heartbeat is missing | the worker's claim |
| processing | «Стискається: крок N з 7 — label, M хв» (з 8 when simplified, «label, друга спроба» on the retry), the label one of «матеріали», «дублікати», «зайве», «вершини», «спрощення», «текстури 512», «WebP», «квантування»; a heavy upload also shows «Модель важка: …» | the last pass and the validator |
| ready | «Готово: in → out МБ, N деталей, K трикутників», the preview, «Підтвердити — показувати на столах» | «Підтвердити» moves the result into `catalog_media` and deletes the job; «Видалити» drops it |
| failed | «Не вдалося:» and the sentence | «Видалити», or another upload, which replaces it |

The preview reads the job's own bytes and never takes the card's snapshot: a picture of a model nobody confirmed must not become the thumbnail of the one the floor sees. The kiosk never reaches a pending model — the four routes sit behind the write right, and the reader the stations use reads `catalog_media`, where nothing pending is ever stored.

**The worker's sentences**, beside the validator's own:

| The refusal | When |
|---|---|
| «Серверу не вистачило пам'яті (3 ГБ) на кроці «…» — експортуйте без зайвих текстур або стисніть на своєму ПК (scripts/model-pipeline)» | the cgroup killed a pass (exit 137) |
| «Обробка перевищила … хв на кроці «…» — модель завелика для сервера; стисніть на ПК» | one pass past 15 minutes, or the job past 45 |
| «Інструмент стиснення відмовив на кроці «…»: …» | any other non-zero exit, quoting the tool's last stderr line |
| «Після стиснення … МБ — більше за 16 МБ; спростіть експорт (менше деталей або текстур) або стисніть на ПК» | the compressed result past the stored cap |
| «Обробка двічі перервалася — модель завелика для сервера; стисніть на ПК» | the job was interrupted twice — the worker restarted under it, which is what a memory kill of the whole process looks like |
| «Сервер спростив модель до N трикутників, але стеля 500 000 — спростіть деталі в CAD» | both `simplify` attempts left the result over the viewer's ceiling; the input is kept like any failed job's |

**Measured 24.10.2026** (synthetic grids, the real CLI 4.5.0, 2 CPUs and 3 GB as the worker runs): the full chain on 1–4 M triangles took 4–16 s, the slowest pass ≤ 3.4 s, the peak ≤ 1.4 GiB; end to end through the door and the worker, a 332.8 MB export went 3 960 500 → 360 130 triangles in 40.6 s including the retry — the first try at `--error 0.001` stopped at 2 729 146. The owner's 851 183-triangle export and the plant's own timings are not measured yet.

The uploader is told once per outcome in Telegram (`model_processed`, never muted — a direct word about one's own act). Without a linked chat, the panel is the channel.

**The spool.** `/var/spool/prometheya/models`, the `model_spool` named volume, mounted in `backend` (which writes the upload) and `model_worker` (which reads it). The Dockerfile creates the directory owned by the process user, so the volume belongs to it from its first mount. During the passes two files of one job exist at a time, the previous one deleted. The input is deleted on `ready` — the result is in the row — and kept 24 hours on `failed`, at `<job id>.in.glb`, so a refusal can be argued with: `docker cp prometheya_model_worker:/var/spool/prometheya/models/<id>.in.glb .`, then `prepare.sh` on it. An hourly sweep deletes files no queued or processing job names once they are older than that. Not in the backup: the spool is transient (`docs/backups.md`).

**What keeps a bad file from hurting the plant.** The parser is sharp and libvips on a file a person chose, so the container is capped on every axis: a read-only root with `/tmp` on tmpfs and the spool the one place it writes, every capability dropped, no new privileges, 256 processes, two of the four cores (the API and Postgres keep the other two), 3 GB of memory. A job orphaned by a restart goes back to the queue at start and once an hour; the second interruption fails it, so a model that kills the loop cannot kill it forever. The heartbeat is a Redis key refreshed every 30 seconds with a 90-second life; the plant's health report names the worker only while a job has waited in the queue for more than two minutes — a plant with an empty queue never hears about a worker that is not running — and `/health`, the deploy gate, does not wait for it. Compose starts the worker beside the backend rather than after its health check, so the deploy's rollback step still runs when a new backend is unhealthy; until the backend's migrations have made the jobs table, the worker's query fails, is logged and is retried every five seconds.

## When the model renders blank

The trap first, because it is the one that costs a full day.

**`Frontend/nginx.conf` listens on port 80 and carries no `Content-Security-Policy` header at all. `Frontend/nginx-ssl.conf` line 34 does.** The wall tablets are bookmarked to the port-80 host. So a model that needs a WebAssembly decoder — Draco, meshopt, KTX2 — loads and renders perfectly on the tablet the engineer tests on, and is silently blank on the public host, with no error message anywhere a person would think to look. The console entry, if anyone opens a console on a phone, is a CSP violation on a script the page never appeared to request.

That is why the pipeline stops at `quantize` and why the upload refuses those three extensions outright: `script-src 'self'` with no `wasm-unsafe-eval` is what the plant runs on HTTPS, and Draco additionally wants `worker-src blob:`.

If a model is blank, check in this order:

1. **Which host is it blank on?** Working on the tablet and blank on `svarog.net.ua` is the CSP split above and nothing else. Re-run the pipeline; the file is carrying a decoder.
2. **Does `python scripts/check_model.py` accept the file that is actually stored?** Not the file on the engineer's disk — download it from the card and run the check on that. A replaced model is a new URL, so a stale one being served is visible as a digest that does not match.
3. **Is the camera outside the model?** A model whose `frame_box` covers the whole scene rather than the pack draws the battery small, not blank, but a strongly asymmetric export can put it off screen. Re-export the pack alone.
4. **Is every layer unticked?** Every switch off is an empty canvas and it looks exactly like a broken viewer.
5. **Does the browser support WebGL2 at all?** An old Android on the floor is the remaining case, and it is the one this document cannot fix by re-exporting.

## When the model renders white

A blank canvas and a white model are different faults. A white model means the
geometry arrived and every picture inside it was refused: `GLTFLoader` answers a
refused image with a material that has no `map`, and `loadTextureImage` swallows
that with `.catch(() => null)`, so the pack draws in its bare `baseColorFactor`
and nothing anywhere says a word.

**The cause is `URL.createObjectURL`.** For a texture packed into the `.glb` —
which is every texture we store — stock three.js wraps the bytes in a `Blob`,
takes a `blob:` address for it, and then *fetches that address*. To the
Content-Security-Policy that is an ordinary network request, so `connect-src`
decides it. Ours is `connect-src 'self' wss: https://*.sentry.io`
(`Frontend/nginx-ssl.conf` line 34) and lists no `blob:`.

Measured on 07.09.2026 against the stored 6S3P pack (four decoded materials,
34 WebP images) in a page carrying `img-src 'self'; connect-src 'self'`: 34
`Fetch API cannot load blob:…` violations, no error on screen, and a pack drawn
entirely white — holder, cells, wires and strips all one colour. With `data:`
allowed as well the result is identical; the probe passes and the textures still
do not. `img-src` matters separately and earlier: `EXT_texture_webp` decides
whether the browser can do WebP by loading a one-pixel `data:` URI into an
`<img>`, and a CSP without `data:` turns that into «this browser cannot do
WebP» — which, because the file lists `EXT_texture_webp` as required, throws and
the viewer shows «Модель не відкрилася» instead.

**So `useModelScene.ts` must not let the loader take that path.** Decode a packed
image straight from its bytes —

```js
const bitmap = await createImageBitmap(new Blob([bufferView], { type: mimeType }), {
    premultiplyAlpha: 'none',
});
const texture = new THREE.Texture(bitmap);
texture.needsUpdate = true;
```

— and no URL exists for a policy to have an opinion about. The same two lines
also retire the WebP probe: `createImageBitmap` on a WebP `Blob` answers the same
question without an `<img>` and without `data:`. Widening the CSP instead would
work and is the wrong trade: `blob:` in `connect-src` is a permission the whole
application then carries so that one viewer can talk to itself.

The viewer says so out loud as well, because a fault this quiet deserves a
second check that does not depend on the first one working. `texturesAreMissing`
in `useModelScene.ts` counts the textures the file declares and then walks the
loaded tree for a material carrying a `map`: pictures declared and not one of
them arrived is a page that failed, and the line under the canvas reads
«Текстури не завантажилися — колір деталей несправжній. Оновіть сторінку; якщо
колір не повернувся, покажіть цю картку програмісту.» The model stays on screen
beneath it — the shape and the part count are still true, and only the colour is
not.

## The layers

| Code | Default label (`LAYERS`) | Reference node count |
|---|---|---|
| `cells` | Комірки 21700 | 162 |
| `weld_strip` | Нікелева стрічка | 14 |
| `balancer` | Балансир | 24 |
| `holder` | Холдер | 6 |
| `power` | Силовий провід | 14 |
| `insulation` | Ізоляційні кільця | 18 |
| `solder` | Точки пайки | 7 |
| `shell` | Корпус | — («Ж-2c»; neither reference pack has a case) |
| `other` | Інше | — («Ж-2c»; the remainder, drawn muted in the viewer) |

The label column is the default only: since «Р-25g-a» the label on every screen and table is a row of `layer_labels`, renamed for the whole plant on «Система» («Назви деталей», below). The counts are what the reference pack produced and what the test suite asserts. They are not a rule about other batteries: a layer no part of a given model has is dropped from the manifest rather than shown as a disabled checkbox, because a battery without a balancer is a real product and not a fault.

**The layer code is written into the file at upload and read back in the browser from `object.userData`. It is never matched by CAD name in the browser.** `GLTFLoader` sanitises every node name it loads — `JST XH2.54 7P` arrives as `JST_XH254_7P` — so a viewer matching on the CAD name would not throw, would not log, and would tick a checkbox and hide nothing. The classification happens once, on the server, in `core/battery_layers.py`, and the result goes into the glTF `extras` of each mesh node and into `catalog_media.layers` for the checkbox list.

The corollary for whoever changes the CAD: after any rule a director made (below), the layer is decided by the ancestor's name — by the table, else by a family word in it, else «Інше» — and grouping by material instead is not an option — the material named `Nickel` spans eleven distinct parts, and the holder is painted with a material called `Connector cover1`. The one exception is a name the CAD gives a body by itself (`Difference`, `Union`, …): since «Р-25h» such a name says nothing, and the part above it, then the material, decide (below).

**«Р-25e» — the second CAD tree, the root assembly, nameless bodies.** The owner's second export, `3S4P_EVE50PL.glb` (24.10.2026, 604 mesh nodes), was refused over ten names. Four things changed, and nothing else:

- **Two trees in one table.** `PART_LAYERS` now describes both exports: the first's names (`Cell_21700 _Sams_50S`, `JST XH2.54 7P`, `Difference` — out of the table since «Р-25h», the two `od=… id=…` cables, …) and the second's (`Cell_21700_EVE 50PL` → cells, `JST XH2.54 4P` → balancer, `Duct tape_2x6` → insulation, the `Connector XT60H-F` group → power). `normalise` drops the CAD's instance mark `#N` the way it drops the exporter's copy index `_N`, in either order, so `insulating ring 21700#1_1` is `insulating ring 21700`, and the first tree's `Connector XT60H-F#1` and the second's `Connector XT60H-F` are one key.
- **The root assembly is not a part.** Both files are SimLab glTF with the same top: node 0 unnamed, carrying only the Y-up axis matrix, and the CAD's root assembly as node 1 under it (`Assembly-160`, `Assembly-424`). That name is the file's, not a part's. `_ancestor_name` never returns the topmost named node (no named node above it) when other named nodes hang below it; a single-part model, whose topmost named node has only `Geom3D` wrappers below it, keeps that name as the part. The test is not «a node without a parent» — node 0 is the one without a parent, and it has no name.
- **Nameless bodies go by material, named ones never do.** A body with a part name above it is placed by that name (the table, then the family words, then «Інше» since «Ж-2c») — an unknown name is never rescued by its material. A body with no part name above it (39 in the second file, 4 in the first) is placed by a material NAME that is a material: `Nickel`, `Welding point` → weld strip, `solder` → solder, `Paper1`, `Reinforced tape`, `Reinforced Black tape` → insulation (`MATERIAL_LAYERS`).
- **A CAD appearance is never evidence.** `[Color I05]`, `*2` — anything in square brackets or starting with `*` — is a swatch the CAD painted on, and it is skipped in code, not merely absent from the table. A nameless body that carries only an appearance lands in «Інше» («Ж-2c»), listed by that appearance.

Measured on the real files: the reference `6S3P_50S_STR.glb` classifies exactly as before (162 / 25 / 48 / 12 / 14 / 18 / 7 on the source, 4 by material, every assignment identical); `3S4P_50S.glb` is accepted; `3S4P_EVE50PL.glb` leaves no unknown name and 12 nameless bodies (`[Color A05]` ×4, `[Color I05]` ×8) — the faces on the weld pads. For the CAD author the second sentence means: those bodies sit loose under the assembly; group them into a part with a known name (or name them), and the file goes through.

The classifier is linear in what the file contains, because the file is whoever uploaded it: the part names are found in one top-down pass over the tree (never a walk up from every node — that was nodes × depth), `normalise` strips the copy marks with a loop from the right (the regular expression it replaced was quadratic on a name like `_1_1_1…x`), a name past `MAX_NAME_CHARS` (256) is never looked up — neither by the table nor by the family words — and lands in «Інше» cut to that length, and the tree is capped at `MAX_NODES` (5 000) before any walk starts.

**«Ж-2c» — the matching order (28.10.2026).** The owner's third upload was refused over ten names (`Cell_21700_EVE 50E`, `Duct tape_2x9`, `OuterShell`, `Strip 3P`, …), and his answer was that any model must be accepted and its parts sorted sensibly. A named part is now placed in three steps, and the first that answers wins:

1. **The exact table** — `PART_LAYERS` and the `Kvadrat_` prefix, the names measured on the two reference exports. It stays first and is never overruled: `od=1,7 cm id=0,7 cm` is the balancer harness even though the family words would call any `od=` a power cable.
2. **The family words** — `FAMILY_RULES` in `core/battery_layers.py`, a case-folded substring of the normalised name (after the copy marks `_N` / `#N` are dropped), in this order, the first family that matches winning:

   | Order | Words in the name | Layer |
   |---|---|---|
   | 1 | `duct tape`, `tape`, `kapton`, `insul` | `insulation` |
   | 2 | `balancer`, `bms`, `jst` | `balancer` |
   | 3 | `xt60`, `xt90`, `anderson`, `connector` | `power` |
   | 4 | `wire`, `cable`, `od=` | `power` |
   | 5 | `strip`, `nickel` | `weld_strip` |
   | 6 | `holder` | `holder` («Р-25h») |
   | 7 | `shell`, `case`, `housing`, `cover`, `outer` | `shell` |
   | 8 | `cell` | `cells` |

   The order is the rule: `Connector cover` is a connector, `Cell insulator` insulation, `Balancer wire` the balancer. A JST plug is the balancer and an XT60 the power lead, as the exact table already classes them; a bare wire or cable is «Силовий провід», the one cable layer there is. A substring and not a whole word, because CAD glues words (`OuterShell`).
3. **«Інше»** (`other`) — everything still unknown. A switch like the others, last in the panel, drawn in one matte material in the page's muted ink (`--color-ink-muted`, read once at load) so an unsorted part never passes for a real component. Its manifest entry carries `unknown_parts`: the distinct names, then each nameless body as «без назви (its materials)». The upload answer, the ready job and `check_model.py` print «Модель прийнято; N деталей без групи показано в шарі «Інше»: …»; the viewer prints «N деталей без групи — назвіть їх у CAD або дочекайтесь перейменування у переглядачі» under the switches. A nameless body still goes by its material first, and to «Інше» when the material says nothing.

A layer no part has is still dropped from the manifest, «Інше» included. The two reference exports classify exactly as before — `by_family` is 0 on both, and every count in the table above is unchanged; the report now carries `layers_resolved_by_family` and `layers_other` beside `layers_resolved_by_material`. On the owner's ten names: the two cells → `cells`, `Duct tape_2x9` → `insulation`, `OuterShell` → `shell`, the four strips → `weld_strip`, and the two the refusal did not print land in «Інше» unless a family word names them.

**«Р-25h» — a CAD artefact name says nothing (26.11.2026).** On the plant's one stored model (card 13, PRO-3S6P-21700-50S-01, 387 nodes) the «Холдер» layer held three bodies and none was a holder: node 42 `Difference` under `XT90H-F with cover` (material `Connector`, a piece of the XT90 cover) and nodes 359 and 365 `Difference` straight under the root assembly (material `solder`, the joints of the two power wires). All three reached `holder` through the exact table's `"difference": "holder"`, written for the first export, where `Difference` happened to be the two slotted plates. `Difference` is what the CAD calls any body it cut; the name is the operation's, not the part's.

- **The set.** `CAD_ARTEFACT_NAMES` in `core/battery_layers.py`: `difference`, `union`, `intersection`, `body`, `solid`, `cut`, `extrude`, `mirror`, matched on the normalised name after trailing digits and separators are stripped (`is_cad_artefact`: `Extrude12`, `Body-3`, `Union (2)` are artefacts). `difference` left `PART_LAYERS`. Only `Difference` is seen on the plant; the rest are there because without the set they fall to «Інше» anyway, so asking the part above can only help. **The set grows from the census, never from guesses:** a name goes in when a stored model shows it as a body name that no table or family word recognises and that is the CAD's own. The census on the stored model (`scratchpad/r25h/census_today.py`, every unrecognised node name with its count): before — `Assembly-159` ×1 (the root assembly, correctly never a part); after — the same plus `Difference` ×3, now placed by the steps below. Nothing new to add.
- **The order of asking**, for a body whose part name is an artefact, after the owner's rules (which still run first — card by node, by name, by look, then the plant's by name): (1) the first ancestor up the WHOLE chain that the exact table or a family word recognises gives the layer — an unknown group in between is passed over, the root assembly never counts; (2) else the body's material through `MATERIAL_LAYERS` (the table nameless bodies use); (3) else «Інше», listed in `unknown_parts` as the name. On the 3S6P: the cover piece follows `XT90H-F with cover` (family word `xt90` → «Силовий провід»), the two joints follow `solder` → «Точки пайки». The family words gained `holder` (row 6 above) so a group named `Holder 6S3P` is recognised as an owner — it was `Difference` alone that used to say «holder».
- **The reason.** `Classification.sources` gained `ancestor`, and `Classification.reasons` carries the ancestor's CAD name or the material's name per mesh node. The tuning answer's every group has `reasons: [{pid, kind, name}]`, kind `name` / `ancestor` / `material` / `rule` / `other` (`catalog_tuning_service._reason`); the one-part editor prints one muted line «Чому в цьому шарі: за назвою | за деталлю вище: {name} | за матеріалом: {name} | ваше правило» (`tuningLogic.reasonWords`), and nothing for «Інше», which says so itself.
- **The version.** `battery_layers.CLASSIFIER_VERSION` (2) is written into the root `extras.classifier` of every battery stamp; a file without it reads as 1 (`catalog_media_service.stamped_classifier`). Raise it whenever the same file and the same rules would classify differently — that is what makes the stored files move.
- **The restamp at start-up.** `catalog_tuning_service.restamp_older_classifier`, started by `main.lifespan` as a background task after the scheduler (never in quarantine). For every battery `model3d` row it takes the row `FOR UPDATE SKIP LOCKED` in its own transaction, reads the stamped version off the event loop, and leaves a current stamp untouched; an older one is restamped with the rules in force (`_restamp_in_force`, actor «Система», no drafts published), the 16 MiB stored cap still refusing an oversized result (logged, rolled back), and the journal gets «<виріб>: модель на столах переписано за новим порядком шарів». The log says `[MODELS] Restamped by the current classifier: batteries [...]`. Run twice, the second pass changes nothing; two processes at once skip each other's locked rows and re-read the version under the lock. A row whose file cannot be read is logged and skipped.

Counts on the stored 3S6P, mesh nodes by layer, before → after: cells 162 → 162, insulation 19 → 19, weld strip 16 → 16, balancer 14 → 14, power 13 → 14, solder 2 → 4, holder 3 → 0. `tests/fixtures/plant_model_3s6p_tree.json` (names, children, meshes and material names — no geometry; the GLB never enters the repo) pins them, and the synthetic 6S3P pin keeps 162 / 14 / 24 / 6 / 14 / 18 / 7 with its six `Difference` bodies under a `Holder 6S3P` group. The old 6S3P reference file is stored nowhere any more, so there was nothing to rewrite for it and no migration.

## Names, layers and views as data (Р-25g)

Four rows, built 07.11–12.11.2026, in this order: «Р-25g-a» made a part's group and name rows and the publish one restamp; «Р-25g-b» built the tuning screen and let it tune a processed model before «Підтвердити»; «Р-25g-c» gave each station its own view of the model; «Р-25g-d» gave the plant-wide half — the layer labels and the plant's rules — a screen on «Система», and made the models that lag behind them visible and refreshable.

Since 07.11.2026 a part's group and its Ukrainian name are rows, not code. Two CAD exports in seven weeks each needed a code change and a deploy to leave «Інше»; now a director names the part on the card and publishes, and the file on the tables is rewritten once. The routes are in `api/routers/catalog_tuning.py`, the logic in `services/catalog_tuning_service.py`, the classifier and the rule types in `core/battery_layers.py`, the stamp and the restamp in `services/catalog_media_service.py`.

**The rule order.** `classify(gltf, rules)` places every mesh node by the first step that answers:

1. **The card's rules** — by node (`match_kind='node'`, the node index, valid only for the geometry it was made on), then by the CAD name, then by the appearance (the sorted, de-duplicated material names of a nameless body: `[Color I05]`).
2. **The plant's rules** — by the CAD name only. A plant rule by appearance is refused by the schema (`ck_part_rules_card_only_kinds`) and ignored by the classifier if one is ever hand-written: `[Color I05]` on another battery may be anything.
3. **The exact table** (`PART_LAYERS`, `Kvadrat_`), then **the family words**, then **the material** of a nameless body, then **«Інше»** — the order «Ж-2c» set; a body named by a CAD artefact (`Difference`) asks the recognised part above it, then its material, then «Інше» («Р-25h»).

A rule carries a layer, a name, or both; a rule with only a name names the part and leaves its layer to the steps below. Without rules the classifier gives exactly what it gave before — the reference pack's 162 / 14 / 24 / 6 / 14 / 18 / 7 is asserted both ways. The match key is the CAD name after `normalise` (copy marks dropped, case folded), the same key the table uses. A material clone that `split_by_layer` renamed (`Nickel (weld_strip)`) answers to its own material: the classifier strips the ` (layer)` tail, so a restamp classifies the stored file exactly as the upload classified the source, and part keys stay stable.

**Who decides the scope (the owner's answer «a» to q1).** A name rule for a part the CAD named is the plant's — every card with that name gets it — unless the rule is marked `card_only`. An appearance rule and a node rule are always the card's.

**The stamp.** Every mesh node's `extras` carries `layer`, `part` (`n:<key>` for a named part, `a:<appearance>` for a nameless body — two nameless bodies of the same materials share a part), `pid` (the node index) and `name_uk` (the rule's name, else the layer's label). The root `extras.layers` manifest takes its labels from `layer_labels`, keys and types unchanged; the root `extras.stage_views` carries the effective views of all four stages on every battery stamp since «Р-25g-c» (see «Stage views» below).

**The restamp is idempotent.** `restamp(content, inputs=…)` re-reads the stored gzip, re-classifies, rewrites the JSON chunk only — the BIN chunk, the meshes, accessors, materials and images byte-identical — and packs it with `gzip mtime=0`. The same file and the same rules give the same bytes and the same sha, so a publish that changed nothing writes nothing and keeps the `?v=` every station has cached. A rule moving a node into another layer does not re-split its material: the look stays what the upload made, only the switches move.

**The draft and the publish.** `PUT …/model3d/tuning/rules` saves a draft (`state='draft'`): it changes nothing on the tables. `POST …/model3d/tuning/publish {base_v}` makes the card's drafts live — and a plant draft only when this card's model has that part — restamps the file once, and answers 409 «Модель змінили, поки ви налаштовували (who о HH:MM). Оновіть сторінку — ваші чернетки збережено» when `base_v` is not the version on the tables. A new version only when the sha moved; the snapshot (`thumb`) is cleared only when the membership of «Інше» changed, because that is the only change a snapshot shows. The journal line reads «…: показано на столах: N змін».

**The refusals, verbatim.** «Назва порожня — напишіть, що це за деталь»; «Назва містить російську літеру «ы» — напишіть українською» (the letter named: ы, э, ё, ъ); «Назва довша за 60 символів (61) — скоротіть її»; and one name for two groups of one model: «Назва «…» вже є у цій моделі (шар «…»). Оберіть іншу — або перенесіть деталь у ту саму групу». The duplicate is checked against the names people gave, not against the default labels — two parts both called «Холдер» by default are not a conflict.

**Nothing is deleted.** A replaced draft, a withdrawn rule and a plant rule taken off the dictionary are retired (`retired_at`, `retired_by_name`), never DELETEd. Every action writes one «Каталог» line at once — «деталь «…» ×N: назва «а» → «б»», «шар «…» → «…»», « — для всього заводу» for a plant rule.

**Every path that stores a model stamps with the rules live at that moment**: the direct upload (≤ 6 MB), the worker's result, and «Підтвердити», which restamps the ready job, so a rule added while the job waited is on the card.

**The plant's dictionary** — `GET /api/v1/catalog/part-rules` and `POST /part-rules/{id}/retire`, `GET /layer-labels` and `PUT /layer-labels/{code}` (a label of 1–40 characters, or `null` for the default) — is MANAGE_SYSTEM, and since «Р-25g-d» it has a screen: «Назви деталей» below. A station reads none of these routes; it gets the names inside the file at the next `?v=`.

### Tuning a processed model before the confirm (Р-25g-b)

On 11.11.2026 the plant had no confirmed model and one processed model (`6S3P_EVE50E.glb`, 389 parts) waiting for «Підтвердити» since 30.10 — processed before «Р-25g-a», so its bytes carry `extras.layer` and no `part` / `pid` / `name_uk`. The tuning routes read only the confirmed `catalog_media` row, so the one model that most needed names could not be tuned. Since «Р-25g-b» the tuning screen has two subjects.

**The subject.** `GET …/model3d/tuning?subject=live|pending` (default `live`). `pending` is the card's READY job — `model_jobs.load_ready`'s semantics, handed to `catalog_tuning_service` as a `PendingFile` by `model_jobs.pending_file`, because `model_jobs` imports the tuning service and never the other way. The same classifier runs over the job's bytes; it works from the CAD names, so a file without stamps is no special case. No ready job — queued, processing, failed or none — is 404 «Обробленої моделі немає — оновіть сторінку». The answer adds `subject`, `pending` (`{job_id, v, original_name, size_out, finished_at, uploaded_by_name}`, `v` = the job's `sha256[:16]`, as `job_view` gives it), `live` = null on a card with no confirmed model, `base_v` = the subject's own version, `stale` always false for `pending`, and `geometry_sha` of the job's file. `PUT …/tuning/rules` takes the same `subject`: the part must exist in THAT file and a `node` rule is pinned to THAT file's geometry, with every refusal unchanged. The draft row belongs to the card, not to a file — the one written on the pending model is the row a later publish of the confirmed model picks up.

**The drafted groups.** `groups[]` is the tree as it will be once the drafts are live — what the person is building and what the screen paints part by part, by `pid`, so the browser holds no rule logic. Each row's `layer`, `layer_label`, `name_uk`, `mark` and `guessed_word` are the drafted reading; `draft` says the row differs from what is live, `was` carries the live `{layer, layer_label, name_uk}` when it does, and `members` lists only the parts whose own values differ from the row (a rule on one node; empty for almost every group). The row is the value most of the group's parts share, a tie going to the lowest pid's — one renamed part of eight does not rename the row. With no drafts the answer is the old one plus `draft: false, was: null, members: []`. Each `drafts[].diff` names its `pids`.

**The confirm with drafts.** `POST …/model3d/pending/confirm` takes an optional body `{with_drafts, base_v}`; no body is the old press (the answer gains `published: 0`). `base_v` other than the job's `v` is 409 «Обробили іншу модель, поки ви налаштовували — оновіть сторінку. Ваші чернетки збережено», the job and the drafts untouched. `with_drafts: true` on a battery makes the card's relevant drafts live — `catalog_tuning_service.make_drafts_live`, the one flip `publish` also calls: the card's own drafts and the plant's whose part this file has, the live rule of the same identity retired — in the same transaction as the job's delete and the store; the result is stamped with the rules live after it, so one press is one version. The journal gets «Підтверджено 3D-модель …» and, when N > 0, «<виріб>: показано на столах: N змін»; the answer is `stored_view` plus `published`. A cell or a material ignores `with_drafts`.

**The word to the uploader.** For a battery card the `model_processed` message now ends «Назвіть деталі й підтвердьте: Панель › Каталог › Батареї → картка виробу → «Налаштувати модель»», with a button «Налаштувати модель» to `/panel/catalog/batteries?model=<id>` on `FRONTEND_URL` when `telegram_service.public_button_url` accepts the address (a LAN address in a button makes Telegram refuse the whole message, so then the words stand alone). A cell and a material keep «Перегляньте й підтвердьте: …».

### The tuning screen (Р-25g-b)

«Налаштування моделі» is one battery's model as a tree of parts beside the
scene, where a director names a part in place, moves it to another layer and
sends the result to the tables. Built 11.11.2026 against the routes above.

**Where it lives.** Inside the panel, at
`/panel/catalog/batteries?model=<battery_id>` («Каталог › Батареї» since «Р-27d» 3d-3; the old address redirects with the query): `ModelsPanel` reads the
parameter and draws `ModelTuningScreen` (its own lazy chunk) in place of the
list; `BatteriesTab` forces «Моделі» while the parameter is there. The card's
editor state stays underneath, so «Назад до картки» and the browser's Back land
on the same card; a cold load (a reload, the Telegram link) gets «Назад до
картки» as «remove the parameter and open that card». An unknown id says
«Виріб не знайдено» with a way back. The screen opens by itself after a battery
model is accepted (≤ 6 MB: on the tables at once, edits are drafts; bigger: the
processing state, which becomes the tuning state when the 5-second queue poll
sees `ready`), and from «Налаштувати модель» beside «Переглянути в 3D». For a
battery the queue block's ready job no longer previews and confirms in the card:
it says «Модель оброблено. Перевірте деталі й підтвердьте на екрані
налаштування» and opens the screen. Cells and materials are unchanged.

**The card's unsaved fields are never dropped («b2-fix-1»).** «Which card is
open» stays underneath, but `BatteryCardModal` unmounts while the screen is up
and reseeds its fields from the row on the way back. So while the form holds
anything the server has not taken (`draftChanged` in `cardDraft.ts`, or a
changed bill of material), both «Налаштувати модель» and «Відкрити
налаштування моделі» are disabled with «Спершу збережіть зміни картки —
інакше вони загубляться» beside them, and the automatic opening after an
upload does not happen — the model still lands, the button waits.

**Which model it tunes** is read from the card's queue state by
`screenStateOf` (`tuningLogic.ts`), never chosen by the person: a queued or
compressing job → the processing state; a `ready` job → subject `pending`
(«Ще не на столах»; «Підтвердити — показувати на столах» sends
`{with_drafts: true, base_v}`); a failed job → its refusal, then «Налаштувати
модель, що на столах» if there is one; no job → subject `live` («На столах:
версія від DD.MM · чернетка: N змін», one button «Показувати на столах: N змін»,
or «Оновити модель на столах» for a stale file with no drafts); neither → «У
цього виробу ще немає 3D-моделі». A 409 on either button is shown as the
server's sentence and the state is read again — the drafts are on the server.
A confirm, or a publish answering `thumb_reset`, makes the next first render of
the live model take the card picture through the old `PUT …/model3d/thumb`.

**The scene's part states.** `partStates.ts` turns the screen's React state
into one state per part: `hidden` (its layer switched off, or its own eye),
`ghost` (another group is selected), `shown`. `useModelScene` paints them on
demand — the ghost and the accent are cached clones per source material, so a
material that meshes share is never mutated, and the originals are restored
from scratch on each paint. A selected group glows in `--color-accent`; a ghost
part cannot be picked. The drafted layers reach the scene too
(`setLayerOverrides`), so a part moved out of «Інше» wears its own materials
before anything is published.

**The pid** joins a part of the scene to a row of the server's tree. It is the
glTF node index: the stamp `extras.pid` when the file carries it, else the
loader's own record (`parser.associations`, `partIdOf` in `layerToggles.ts`) —
the plant's only model has no stamps, and the two agree on a GLB built in
`layerToggles.test.ts`. A rule on one opened part is `match_kind: "node"` with
`media_sha` = the tree's `geometry_sha`, and the editor says it must be given
again after a new upload.

**What is not saved.** The eyes, the selection, the open layers and groups, the
search and the filter are React state and go with the page. Only the editor
(one `PUT …/tuning/rules` per save, the text kept and the refusal under the
field when the server says no), «Скасувати чернетку» and the two header buttons
write. The browser holds no rule logic: it paints `groups` as the server sent
them, the tree «as it will be» once the drafts are live.

### Stage views (Р-25g-c)

Each station kind sees a battery's model its own way: each of the nine layers
is `shown`, a `ghost` (25 % opacity, no depth write, never answers a touch) or
`hidden`. Built 11.11.2026.

**The defaults live in code** — `Backend/core/stage_views.py`, pure data, one
view per station kind, every view naming all nine layers:

| Stage | Shown | Ghost | Hidden |
|---|---|---|---|
| Збірка (`assembly`) | cells, holder, insulation | shell, other | weld_strip, balancer, power, solder |
| Зварювання (`welding`) | weld_strip, cells | holder, insulation, shell, other | balancer, power, solder |
| Паяння (`soldering`) | solder, balancer, power, weld_strip | cells, holder, shell, other | insulation |
| ВТК (`testing`) | all nine | — | — |

The order of a view's keys is part of the data: the station's legend lists the
shown layers in it, so «Паяння» reads «Точки пайки · Балансир · Силовий провід
· Нікелева стрічка» — what the stage works on first. The stage names come from
`TaskType` and `core.defects.QC_STAGE`, not from a second dictionary.

**A card's overrides are sparse.** `catalog_stage_views` holds one row per
(battery, stage) with only the layers that differ from the default; a view put
back to the default stores `{}`. No migration: the table came with
«Р-25g-a». `PUT /api/v1/catalog/battery/{id}/model3d/stage-views/{stage}`
(the card's write right and the tuning writes' rate limit) takes all nine
layers — an unknown or missing layer, an unknown state or an unknown stage is a
422 with a Ukrainian sentence naming it — compares the effective view before
and after, and writes nothing and no journal line when nothing changed. One
journal line per save names only the layers that moved: «<виріб>: вигляд
«Паяння»: Комірки 21700 фоном → показано; Ізоляційні кільця сховано → фоном».

**Saved is not published.** Every stamp of a battery (the upload, the worker,
«Підтвердити», «Показувати на столах», «Оновити модель на столах») writes the
effective views of all four stages into the root `extras.stage_views`, beside
`layers` and `frame_box`; a cell or a material carries none, and a restamp
with the same views gives the same bytes and sha. The tuning state answers
`stage_views` — the stages with their labels, the states, the defaults, the
saved differences, the effective views and `on_file` (what the file being
tuned carries, `null` for a file stamped before the views). A saved view
makes `stale` true until the next publish.

**On the tuning screen** a row above the scene reads «Вигляд: Увесь виріб |
Збірка | Зварювання | Паяння», with «Показати лише точки пайки» beside it.
Choosing a stage applies its effective view through `resolvePartStates` (the
layer's state becomes each part's `own` state; a part's own eye still hides
it), the layer rows carry a three-way control «Показано · Фоном · Сховано»
instead of the eye, the counts read «Показано N · фоном N · сховано N»,
«Зберегти як вигляд «Паяння» для цього виробу» is enabled when the edited view
differs from the effective one, and «Повернути типовий вигляд» when the card
has differences saved. «Показати лише точки пайки» is the solder shown and
everything else a ghost — a look, never saved. ВТК is not offered. The
header's truth line names a view that waits («… · вигляд «Паяння» ще не на
столах»), and «Показувати на столах» is enabled for it.

**At the station** `BatteryPreview` hands the table's stage
(`view.effective_kind ?? view.workplace.station_kind`, the phone's
`workplace.station_kind`) to `ModelViewer`, which reads `stage_views` off the
file at load. With a view the model opens in it, the line under the model
names the shown layers of this model («Вигляд «Зварювання»: Нікелева стрічка ·
Комірки 21700») and one button toggles «Увесь виріб» ↔ «Вигляд зварювання»
(«Вигляд збірки», «Вигляд пайки»). A touch on a shown part names it for 6 s
(`aria-live="polite"`): the file's `extras.name_uk` and the layer's label, or
the label alone when the stamp gave the part its layer's label as its name. A
file without views, the stage `testing` or a viewer without a stage (the
panel) draws the whole product with no legend and asks for no picks — exactly
the picture before. The 12-second turn and its stop on the first touch are
unchanged.

### «Назви деталей» on «Система» and the models that lag (Р-25g-d)

A name given to a CAD-named part is a rule for the whole plant, and a layer's
label is the plant's: the same switch must not be called two things on two
tables. Until 12.11.2026 both could be read and changed only through the API,
and a change left confirmed models whose saved file still said the old words,
with nobody told — the director renamed a layer and the tables kept the old
word. Built 12.11.2026.

**Where.** «Панель» › «Система» › «Назви деталей»
(`Frontend/src/features/control-panel/sections/system/PartNamesCard.tsx`),
`manage_system` like the section, in its own `CardBoundary`, after «Перерви
на заводі». Three blocks, the lagging line first because it is the one that
asks for an action.

**«Підписи шарів».** Nine rows in the viewer's order: the label in force, the
layer's own default when it differs («типова: Холдер»), who changed it and
when. «Перейменувати» opens the field in place: Enter saves, Esc cancels and
does nothing else (the event stops there); the server's refusal — «Підпис
порожній…», a Russian letter, past 40 characters — stands under the field
and the field keeps what was typed. «Повернути типову назву» sends
`label_uk: null`: the server stores the `LAYERS` label as the row, with who
and when, and journals «Підпис шару «Рамка» → «Холдер» (типова назва)». The
body's `label_uk` is required, so an empty body is a 422 and never a silent
return to the default. A label equal to the one in force writes nothing and
journals nothing.

**«Правила заводу».** `GET /catalog/part-rules?limit=200`. The rules not
retired come first — the CAD name (the normalised key), the name on the
tables, the layer, who, when; a plant draft not yet published is in that list
marked «чернетка, ще не на столах» — each with «Зняти правило», which asks
nothing: the rule can be made again, and the row moving into «Зняті правила»
(folded, with who and when) is the durable change on screen. No rules at all:
«Правил заводу ще немає. Вони з'являються, коли на екрані «Налаштування
моделі» дають назву деталі, яка має ім'я з CAD.» A full answer of 200 says
«Показано останні 200».

**The lagging rule.** A label renamed, a plant rule made live or withdrawn, a
default of a stage view changed in `core/stage_views.py` — each leaves
confirmed models whose saved file differs from what the rules now give,
because no file is rewritten until somebody restamps it. `GET
/api/v1/catalog/models/lagging` (`manage_system`) answers `{count, examined,
cut, cards: [{battery_id, name, v, updated_at}]}`: the confirmed battery
models whose restamp with the rules IN FORCE (never a draft — a model with
only a draft does not lag) would give other bytes. Each model is restamped in
memory (`restamp(…, pack=False)`, one `asyncio.to_thread` each, the content
read as columns so the blobs never pile up in the session) and its digest
compared with the stored `sha256`. Bounded: at most `LAGGING_EXAMINE_MAX`
(200) models per call, the oldest `updated_at` first — a refreshed model
moves to the back — and `cut` says more exist. A stored file that no longer
parses is logged and not counted: a refresh could not repair it either. No
bytes are ever in the answer.

**The refresh.** `POST /api/v1/catalog/battery/{id}/model3d/refresh {base_v}`
— the card's write right and the tuning writes' rate limit, a 422 for a cell
or a material. It restamps the confirmed file with the rules in force through
`_restamp_in_force`, the one helper `publish` also runs — no second copy — and
never makes a draft live (that stays the tuning screen's «Показувати на
столах»). `base_v` other than the version on the tables is the publish's 409
«Модель змінили, поки ви налаштовували (…). Оновіть сторінку — ваші
чернетки збережено». The snapshot rule is the publish's: `thumb` is cleared
only when the membership of «Інше» moved, so a renamed label keeps it. A new
version only when the sha moved; then one «Каталог» line «<виріб>: оновлено
модель на столах (назви, підписи, вигляди)». The answer is `{v, changed,
thumb_reset}`; a second call is `changed: false` with no line.

**On screen.** Something lags: «N моделей показують на столах старі назви,
підписи або вигляди» with «Оновити всі». The browser refreshes card by card,
says «Оновлено k із N», and names each card that refused with the server's
sentence («PRO-…»: …); then the count is asked again. Nothing lags: the line
is absent. After a rename or a withdrawal in this section the count is asked
again, and every open tuning screen re-reads its state (`catalogKeys.lagging`,
`catalogKeys.tuningEvery`).

**What the viewer reads.** One source of labels: the stamp writes the
manifest into the file's root `extras.layers` and into `catalog_media.layers`
in the same pass, and each node's `extras.name_uk`. The card viewer's
switches (`buildLayerModel`) and the station's legend (`shownLabels` over the
same groups) read the file, so a renamed label reaches both with the refresh
and the station's next `?v=` — `TestTheRefresh` pins the bytes and the row,
`layerToggles.test.ts` the switch and the legend.

## What the metals look like, and how the viewer is lit

These two belong in one section because they were twice mistaken for each other.
The owner reported an over-lit pack, the lights were turned down, and the pack
was still wrong — because the fault was in the materials. Then the lights were
too low and the picture went dead. The rule that came out of it: **the materials
are repaired in the stored file, the lighting is fixed constants in the viewer,
and neither is ever used to compensate for the other.**

### The materials, repaired at upload

The CAD exporter writes every metal as spec/gloss. `gltf-transform metalrough`
turns that into `metallicFactor` 0 with no roughness written — glTF's default of
1.0, which is paper — and leaves `KHR_materials_ior` at 1000 (a perfect mirror;
glass is 1.5) together with near-white specular textures, over base textures
whose mean brightness measures 219 to 232 out of 255. Four materials arrive in
that state, and they are exactly the four a person needs to tell apart:

| Material | Base colour multiplier | Metallic | Roughness | Specular |
|---|---|---|---|---|
| `Nickel` | 0.70, 0.71, 0.73 | 0.90 | 0.48 | 0.5 |
| `Aluminum1` | 0.72, 0.73, 0.75 | 0.90 | 0.55 | 0.5 |
| `solder` | 0.46, 0.47, 0.49 | 0.70 | 0.60 | 0.4 |
| `Welding point` | 0.18, 0.14, 0.12 | 0.30 | 0.90 | 0.3 |

The base colour TEXTURE is kept and multiplied, never replaced: it carries the
brushed grain of the strip and the burn rings around each weld. What is thrown
away is the sheen — `KHR_materials_specular` is replaced whole, because its two
textures are the near-white maps that caused this and a factor alone cannot
outvote them. Any material not in the table comes out byte-identical.

This runs on the server (`Backend/core/material_looks.py`) rather than in the
browser because the stored file is the single truth for three readers that share
no code: the panel's viewer, the automatic snapshot that becomes the card
thumbnail, and the instruction pages of batch `И`. A fix applied in the viewer
would leave the other two showing the white sheet.

### One material is not one part

`Nickel` is a single material worn by 62 nodes of the reference pack: 54 are the
plated caps and rims of the cells, 7 are the weld strip, 1 is the balancer. So
the numbers that make the strip read as rolled nickel darken the tops of the
cells by the same amount, and the two go on touching each other in the picture —
which is what the owner saw on 07.09.2026.

`split_by_layer` answers it with a second table keyed by **(layer, material)**,
applied in the stamp step after the layer codes are written and before the plain
table above:

| Layer | Material | Base colour | Metallic | Roughness | Specular |
|---|---|---|---|---|---|
| `weld_strip` | `Nickel` | 0.34, 0.32, 0.29 | 0.85 | 0.65 | 0.4 |

The material is cloned once per (layer, material) pair, named `Nickel
(weld_strip)`, and only the primitives of that layer's nodes are repointed at
it; every other wearer keeps the original. The clone is counted in
`materials_corrected`, so a stamped 6S3P reports 5 rather than 4.

Where a mesh is worn by nodes of two different layers, the MESH is cloned as
well — a new primitive list over the same accessors, so no vertex is copied — and
only the split-off nodes are moved onto it. No mesh in the 6S3P is shared that
way (63 meshes across 245 nodes, each inside one layer), but a mesh is an
addressable thing in glTF and an exporter is free to instance one; repainting in
place would repaint the cell cap that shares it.

A second row in that table is a real decision and not a tweak: it means two
parts made of one material have to be told apart in the picture, and the person
who decides that is the owner, looking at his own screen.

### The lighting, fixed in the viewer

| Setting | Value |
|---|---|
| Environment | `RoomEnvironment` through PMREM, and nothing else |
| `envMapIntensity` | 1.0, one global value |
| Key light | one `DirectionalLight` at 0.5 — no hemisphere light |
| Tone mapping | Khronos PBR Neutral (`THREE.NeutralToneMapping`) |
| `toneMappingExposure` | 1.2 |
| Background | the `--color-surface` token, read from CSS |

ACES is what was there before, and it is a film curve: at the exposure that kept
the metals honest it pulled the green heat-shrink (texture mean 81, 188, 75)
towards olive. PBR Neutral is the Khronos curve written for product viewing —
hue-preserving, with its shoulder starting at 0.76, which is what makes a high
exposure safe on the metals.

### The numbers the look was accepted on

Taste was not the instrument. Each material class is rendered on its own with
everything else hidden, `gl.readPixels` is read immediately after `render()`,
and the Rec. 709 luminance percentiles are taken over the pixels that are not
background. Measured 07.09.2026, drawing buffer 1960×1394:

| What | Window | Measured at exposure 1.2 |
|---|---|---|
| Lit face of the green wrap, p75, side view | 175–205 | 193 |
| Top view p50: cap ≥ 1.15 × holder | ≥ 1.15 | 1.17 (234 / 200) |
| Top view p50: holder ≥ 1.15 × strip | ≥ 1.15 | 1.21 (200 / 165) |
| Top view p50: strip ≥ 1.35 × weld | ≥ 1.35 | 1.68 (165 / 98) |
| Model pixels at 255 in any channel | < 0.5 % | 0 % |
| Median model pixel, home view | 0.35–0.72 | 0.65 |

The wrap window is deliberately 12 % to 30 % ABOVE the texture's own luminance
of 157. Matching the albedo exactly was tried first and the owner called it dark
twice, on his own screen, and he was right: a bench under daylight is seen by an
eye that adapts and blooms, and a monitor reproduces neither, so a product
render is exposed above the albedo and the highlights are handed to the tone
curve's shoulder. That is what the shoulder is for.

**1.2 is the ceiling, not a starting point.** At that exposure the Neutral
shoulder is already compressing the caps towards the holder — 1.17 against a
floor of 1.15 — so the next brighter picture has to come from the stage, not
from the exposure. Raising it further flattens the ladder that makes the strip
countable, which is the fault this section began with.

## The viewer on the card

`Frontend/src/features/catalog-media/` holds it: `ModelViewer.tsx` is the box,
the overlay and the column of switches, `useModelScene.ts` is every line that
touches the GPU, and `layerToggles.ts` is the pure part — grouping the loaded
tree by layer code — that can be tested without a WebGL context, which jsdom
does not have.

**three.js is never loaded until somebody asks to look.** `ModelViewer` is
imported with `lazy()`, the panel mounts it only after «Переглянути в 3D», and
`vite.config.ts` puts the library in its own chunk: 622 KB raw, 156 KB gzipped,
measured on the build of 08.09.2026. The same config keeps that chunk out of the
service worker's precache — without the `globIgnores` line the PWA downloads all
622 KB on first visit and the laziness buys nothing, which is exactly what
happened on the first attempt (precache 2,633 KiB against 2,026 KiB now).

Four rules the viewer is built on, each of them a thing that went wrong first:

- **Nothing is drawn unless something changed.** There is no animation loop. A
  frame is scheduled by the controls, by a resize or by a switch, and
  `controls.update()` stops asking for the next one as soon as the damping
  settles — so a card left open on a wall tablet costs no frames a second.
- **`renderer.setSize(width, height)` updates the element's style, and must.**
  Passing `false` as the third argument sizes the drawing buffer and leaves the
  canvas element laid out at its own pixel width — 3592 px wide inside a 898 px
  box — and the model renders outside the visible corner. The symptom is an
  empty canvas with no error, a WebGL context that reports itself healthy, and
  a `toDataURL` that shows the pack drawn correctly. `false` is right in exactly
  one place: the 512×512 buffer the snapshot is taken into, which is restored by
  calling `resize()` afterwards.
- **The snapshot is taken in the same task as a render.** `preserveDrawingBuffer`
  is off, so the buffer is gone by the next task; `takeSnapshot` sets the pixel
  ratio to 1, sizes the buffer to 512², frames, renders and calls `toBlob` before
  yielding. It runs once, only when the card has no `model3d_thumb` yet, and a
  failure to upload is swallowed — a viewer that could not send a thumbnail must
  still show the model.
- **Every layer switch is React's state, and the scene is told.** The visibility
  effect runs off `hidden` and `groups`, never the other way round; a picture
  that disagrees with its own switches is the fault this layer exists to prevent.

Verified in Chromium against the stored 6S3P on 08.09.2026: 245 of 245 parts in
seven groups with the reference counts, `URL.createObjectURL` called zero times
during a full load with textures, a 12,616-byte WebP snapshot, one switch hiding
its six holder parts and «Сховати всі» reaching 0 із 245, and no console error.

## What we have not measured

This section is here so that the numbers above are not read as more than they are.

- **Every render figure comes from headless Chromium on a developer desktop.** The 45.3 MiB VRAM figure, the 66.09 dB comparison and the judgement that this opens on a phone were all taken there. Nothing in this document was measured on a wall tablet or on a shop-floor phone.
- **The plant Wi-Fi has not been measured for this.** 1,972,050 bytes over the wire is a fact about the file, not about how long a director waits for it beside the line. Nobody has timed a first load from the floor.
- **`KHR_mesh_quantization` on the actual tablet GPUs is unmeasured.** three.js reads it and the extension is a node transform rather than a decoder, which is the argument for keeping it — but that is an argument, not a measurement. A GPU that handles quantised attributes badly would show as geometry that is subtly wrong, with no error anywhere.
- **The worker's memory on a real export is unmeasured.** 3 GB is a guess of three to five times the file, against the ≈ 4.9 GiB the plant server had free beside the API on 03.10.2026. The first job on the plant — the owner's 145 MB export — is where it is read: `docker stats prometheya_model_worker` through the seven passes, the peak written here with the date, and `mem_limit` in `docker-compose.yml` set from it.

The first deploy is when to measure all four: open one battery card on a wall tablet and one on a phone from the floor, time the first load, and look at the pack against the picture this document describes.

## Turned from outside the canvas («Р-27z-3», 24.12.2026)

A station's card never gives the canvas a finger: a button lies over it. `useModelScene` therefore has `turnBy(dx)`, a turn on the vertical axis at the controls' own rate (one full turn to the picture's height), and `ModelViewer` lends it through its `ref`. It stops the opening turn, marks the camera as taken (so a resize does not reframe it; `refit` does) and asks for one frame, never a loop. The gesture itself is the station's: `docs/stations.md` «Р-27x».

## The frame of a turning pack («Р-27x», 14.12.2026)

The catalogue frames a pack's bounding sphere, which holds at every angle a hand can turn it to. A station (`autoRotate`) frames less: the pack only turns on its vertical axis there, and on a small glass the sphere's empty poles are room given away. `turntableFit` walks the circle the corners run along and returns the closest camera that keeps all of them in the picture, plus how far under the pack's middle to look, because the near lower corner is what runs out of room first. For the plant's 8S4P (0.46 x 0.70 x 1.91) at the card's 321 x 224 px the camera comes from 3.54 to 2.72, about 30 % larger. The answer is asked of the `autoRotate` prop and not of the controls: the turn stops by itself after a while, and a picture opened whole after that must not shrink. `useModelScene.test.ts` checks the corners through the whole turn.

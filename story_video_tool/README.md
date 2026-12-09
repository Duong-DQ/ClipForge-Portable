# Story Video Tool — CapCut Draft Builder (Phase 1)

Pipeline "Truyện kể có tranh": truyện lịch sử/văn học → AI kịch bản →
TTS (GPT-SoVITS) + vẽ tranh (SDXL) → **draft CapCut tự động** → hậu kỳ 2 phút trên CapCut PC.

**Phase 1 (thư mục này)** = phần đóng gói dự án (Bước 4 của pipeline):
nhận `scenes.json` + audio + ảnh, đo thời lượng chính xác từng file audio,
tạo draft CapCut (ảnh khớp đúng thời lượng audio + hiệu ứng zoom + track giọng đọc)
và file phụ đề SRT khớp timing (thay cho "Auto Captions").

## Yêu cầu

- Python 3.10+ (đã test 3.13.5, Windows)
- ffmpeg trong PATH (chỉ cần cho `make_sample.py`)
- CapCut PC đã cài (để mở draft; test mẫu thì không cần)

```bat
pip install -r requirements.txt
```

## Cấu trúc project đầu vào

```
<truyen-cua-ban>/
  scenes.json        [{"text": "Lời thoại cảnh 1", "prompt": "..."}, ...]
  audio/01.wav       lời đọc từng cảnh (GPT-SoVITS output, phải là WAV)
  audio/02.wav
  images/01.png      tranh minh họa từng cảnh (SDXL/ComfyUI output, 9:16)
  images/02.png
```

Quy ước tên file: `01.wav`/`01.png` (hoặc `1.wav`, `scene_01.wav`, `clip_01.png`...).
Số cảnh = độ dài danh sách trong scenes.json; thiếu file cảnh nào báo lỗi ngay.

## Cách dùng

### 0. Giao diện Web (khuyến nghị — có nút Bắt đầu / Dừng)

```bat
python webui.py
```

Trình duyệt tự mở `http://127.0.0.1:8686`:

- **▶ Bắt đầu** — chạy dây chuyền; **■ Dừng** — ngắt ngay (dừng cả tiến trình con)
- Nút **Tạo dự án mẫu** — tạo thư mục demo `<Thư mục dự án>\_ban_mau` (3 cảnh / 10.5s) để thử ngay
  không cần AI/CapCut. Nút này **tự chuyển form sang chế độ bản mẫu**: ô Văn bản truyện + Tên truyện được
  làm trống (văn bản đang nhập được lưu ra `_truyen_da_luu_<thời-gian>.txt`), chế độ chia part tắt → chạy ra
  **đúng 1 draft** của dữ liệu mẫu, không bị chia theo truyện dài.
- Bật/tắt từng khâu trong phần cấu hình: LLM viết kịch bản, GPT-SoVITS (giọng đọc),
  ComfyUI (vẽ tranh). Khâu nào tắt/thếu dữ liệu thì tự bỏ qua; khâu *Đóng gói draft
  CapCut* luôn chạy nếu đủ `scenes.json` + audio + images.
- Nhật ký chạy trực tiếp, có thanh tiến trình 4 khâu; cấu hình lưu vào `webui_config.json`.
- Nút **🎨 Tạo media tạm** — sinh audio im lặng + ảnh tạm cho cảnh còn thiếu (thuần Python;
  ảnh tạm có nền gradient + số cảnh + lời thoại nếu máy có Pillow, không có thì ảnh màu trơn).
- Nút **🎬 Render MP4 xem trước** — xuất `preview.mp4` bằng ffmpeg (có zoom, khớp tiếng),
  xem được ngay trên máy **không cài CapCut**.

**Quy trình demo trên máy này (không cần AI, không cần CapCut):**

1. Bấm **Tạo dự án mẫu** (hoặc dán truyện rồi bấm **Bắt đầu** để tự chia cảnh)
2. Bấm **Tạo media tạm** (nếu chưa có audio/ảnh)
3. Bấm **▶ Bắt đầu** → ra draft + `subtitles.srt`
4. Bấm **🎬 Render MP4 xem trước** → mở `<project_dir>\preview.mp4` xem thành quả

CLI tương đương: `python preview_video.py --project-dir <thư mục dự án> [--out preview.mp4]`

**Không phải nhập lại mỗi lần:** mọi thay đổi trong form tự lưu ngay (`✔ Đã lưu cấu hình`).
Khi mở trang, tool tự dò 3 service local ở cổng chuẩn — GPT-SoVITS (`:9880`) và
ComfyUI (`:8188`) được phát hiện sẽ **tự bật**, không cần API key. Riêng LLM có preset
1 bấm: **Ollama local (miễn phí, không cần key)**, DeepSeek, OpenAI.

Khâu LLM dùng API chuẩn OpenAI (`/chat/completions`). Khâu ComfyUI cần file workflow
dạng **API format** (export trong ComfyUI) có placeholder `{{PROMPT}}`, `{{SEED}}`,
`{{PREFIX}}`.

### 0.1 Đa ngôn ngữ (tự nhận biết)

- Tool **tự dò ngôn ngữ văn bản truyện** rồi yêu cầu AI tóm tắt + viết lại **bằng đúng
  ngôn ngữ đó**: truyện tiếng Anh → kịch bản tiếng Anh, tiếng Việt → tiếng Việt,
  tiếng Trung/Nhật/Hàn/Nga → giữ nguyên ngôn ngữ gốc.
- Riêng `prompt` vẽ tranh **luôn là tiếng Anh** (SDXL hiểu tiếng Anh tốt nhất).
- Kết quả dò lưu ở `<project_dir>\lang.json` (`{"lang": "vi", "source": "llm-output"}`).
- Khâu giọng đọc: để **Ngôn ngữ text = `auto`** thì GPT-SoVITS đọc theo ngôn ngữ trong
  `lang.json`; muốn ép thì chọn `vi`/`en`/`zh`/`ja`/`ko`.
- Hỗ trợ nhận diện: `vi, en, zh, ja, ko, ru, th, ar` (dựa trên bảng chữ + từ phổ biến).
- Nếu AI trả về khác ngôn ngữ gốc mà văn bản không có dấu hiệu ngôn ngữ rõ ràng, tool giữ
  theo ngôn ngữ văn bản gốc và ghi cảnh báo vào log.

### 0.2 Khung hình cho mạng xã hội

Trong form có **Khung hình video** — chọn preset là xong, không phải nhập rộng/cao (FPS cố định 30):

| Preset | Kích thước | Dùng cho |
|---|---|---|
| 9:16 dọc | 1080×1920 | TikTok, Reels, Shorts, YouTube Shorts |
| 16:9 ngang | 1920×1080 | YouTube, Facebook, video ngang |
| 4:5 | 1080×1350 | Instagram feed (chiếm nhiều màn hình nhất) |
| 1:1 vuông | 1080×1080 | Feed, carousel, album |
| 3:4 | 1080×1440 | Ảnh dọc / tablet |

Preset này áp dụng cho **cả draft CapCut và MP4 xem trước** (canvas draft lấy đúng kích thước).

**Cách xử lý khi ảnh không cùng tỉ lệ khung** (`Chế độ ảnh`):

- **Lấp đầy khung (crop)** — mặc định: ảnh phủ kín khung, mép thừa bị cắt. Đẹp, hợp 9:16.
- **Giữ nguyên ảnh (pad)**: thấy đủ ảnh, thêm viền đen hai bên/trên dưới. Hợp khi tái dùng ảnh dọc cho video 16:9.

Tốt nhất vẫn là cho ComfyUI vẽ ảnh **đúng tỉ lệ** đã chọn (workflow của bạn đặt width/height tương ứng):
khi đó crop/pad không cắt mất chi tiết nào.

### 0.3 Chia truyện thành nhiều phần (nhiều video)

Bật **"Chia truyện thành nhiều PHẦN"** khi truyện dài hơn một video. **Nhập Số phần ≥ 1 là tự bật** (không cần tick ô).

| Ô | Ý nghĩa |
|---|---|
| Số phần | 0 = tự chia theo độ dài; >0 = muốn đúng số phần này **nếu khớp** thời lượng |
| Thời lượng mỗi phần (giây) | Mục tiêu độ dài từng video, ví dụ 60 — **đây là ưu tiên số 1** |
| Tốc độ đọc (ký tự/giây) | Ước lượng để tính ngân sách chữ: tiếng Việt ~13–15, tiếng Anh ~15–17 |

Nếu tổng nội dung không khớp (ví dụ truyện ~350s mà bạn đòi 2 phần × 60s = 120s), tool **ưu tiên thời lượng**:
chia thành `350 / 60 ≈ 6–7 phần` và ghi rõ lý do vào log. Muốn đúng 2 video thì tăng thời lượng mỗi phần
(~175s) hoặc rút ngắn truyện.

**Vật liệu lấy từ đâu:** khi ô "Văn bản truyện" có chữ, tool **luôn chia lại từ văn bản đó** (bỏ qua
`scenes.json`/`part_*` cũ — tránh trường hợp dự án cũ còn 3 cảnh demo làm ra video 10s). Muốn dùng lại
`scenes.json` có sẵn thì để trống ô truyện.

Kết quả trong thư mục truyện (xem 0.4 — mỗi truyện là một thư mục riêng):

```
<Thu muc du an>\<ten-truyen>_<hash>\
  parts.json            <- danh sách phần: tên, số cảnh, thời lượng đo được
  part_01\  scenes.json + audio\ + images\ + subtitles.srt + preview.mp4
  part_02\  ...
```

Mỗi phần được đóng gói thành **một draft CapCut riêng**, tên `<Tên video> - P1`, `- P2`… nên mở CapCut là thấy từng video riêng.

**Cân bằng lại sau khi có giọng đọc thật:** AI chỉ ước lượng theo ký tự, nên khi TTS tạo xong,
tool **đo thời lượng wav thực tế** rồi **quyết định lại số phần theo thời lượng**:
`số phần = làm tròn(tổng thời lượng ÷ thời lượng mỗi phần)`, mỗi phần chia theo mốc thời lượng cộng dồn
nên xấp xỉ đúng mục tiêu (sai số ±1 cảnh ≈ 10–15s). "Số phần" bạn nhập chỉ được giữ khi nó khớp thời lượng
(trong khoảng ±35%); lệch thì tool báo trong log và ưu tiên thời lượng.

Ví dụ: tổng đo được 349s, mục tiêu 180s → **2 phần 169.7s + 179.6s** (không phải 3 phần 115s).

**Đã có giọng đọc nhưng các phần chưa đúng độ dài?** Bấm **🔀 Chia lại phần theo thời lượng** (không cần chạy
lại AI/TTS): tool đo lại toàn bộ wav, chia lại cảnh, copy audio + ảnh theo cảnh và đóng gói lại draft cho từng
phần. Phần thừa được chuyển vào `_old_parts\`. Cùng chức năng ở CLI:

```
python resplit.py --project-dir "<thu muc truyen>" --seconds 180 [--count 2] [--output-dir <thu muc test>]
```

**Lưu ý:** đổi "Thời lượng mỗi phần" rồi chạy lại sẽ chia lại; ảnh của cảnh bị dời phần được **copy theo**,
không cần vẽ lại. Muốn chia lại từ đầu thì xoá `part_*` + `parts.json` (hoặc đổi văn bản truyện một chút).

### 0.4 Mỗi truyện = một thư mục riêng

Ô **"Thư mục dự án"** từ nay là thư mục **CHA**. Tick (mặc định) **"Mỗi văn bản truyện = 1 thư mục riêng"**:
tool tự tạo thư mục con cho từng truyện, các `part_01`, `part_02`… nằm gọn bên trong.

**Tên thư mục lấy từ ô "Tên truyện"** (bỏ dấu, khoảng trắng → `-`), ví dụ nhập `Bach Dang 1288` → thư mục
`bach-dang-1288`. Để trống ô này thì tool lấy đoạn đầu văn bản truyện + đuôi hash.

```
D:\video\du-an\                      <- Thư mục dự án (cha)
  bach-dang-1288\                    <- truyện 1 (do bạn đặt tên)
      story_hash.txt                 <- dấu nhận diện văn bản gốc
      parts.json
      part_01\ ...
      part_02\ ...
  nha-vua-mo-hoi-nghi_4b7c11de\      <- truyện 2 (không nhập tên -> tự sinh)
      part_01\ ...
```

- Cùng **Tên truyện** + cùng văn bản → dùng lại đúng thư mục cũ (chạy tiếp, không tạo bản trùng).
- Cùng **Tên truyện** nhưng văn bản khác → tool thêm đuôi hash: `bach-dang-1288-ce4b833e`, **không ghi đè** truyện trước.
- Đổi Tên truyện → thư mục mới (thư mục cũ vẫn còn nguyên).
- Ngay dưới ô nhập, dòng chữ xanh hiện **đường dẫn thư mục sẽ dùng** để kiểm tra trước khi chạy.
- Tên draft CapCut = tên thư mục, thêm ` - P1`, `- P2`… khi chia part.

### 0.5 File kịch bản đọc kèm thời gian (`kich_ban.rst`)

Mỗi khi có kịch bản (sau tóm tắt, sau khi dán JSON từ Gemini, và cập nhật lại sau khi đóng gói draft),
tool ghi file **reStructuredText** để bạn đọc/thu âm theo mốc thời gian:

```
bach-dang-1288\
    kich_ban.rst          <- bản tổng: mọi phần, mốc thời gian cộng dồn
    part_01\kich_ban.rst  <- bản riêng của phần 1
    part_02\kich_ban.rst
```

Nội dung mỗi file:

```
======================================================================
KICH BAN DOC: Phan 1
======================================================================

:Thu muc: part_01
:Ngon ngu: Vietnamese
:So canh: 4
:Tong thoi luong: 01:02.35 (62.35 giay)
:Nguon thoi luong: do tu file wav

----------------------------------------------------------------------
CANH 01   [00:00.00 --> 00:15.20]   dai 15.20s
----------------------------------------------------------------------

LOI DOC:

    ...

ANH (prompt):

    ...
```

- Chưa có audio → mốc thời gian **ước tính** theo số ký tự ÷ tốc độ đọc, có ghi `(uoc tinh)`.
- Có audio → tool **đo lại từ file wav** (chính xác đến 0.01s) và bỏ ghi chú ước tính.
- Mở bằng VS Code / Notepad++ để đọc, hoặc render sang HTML/PDF bằng `pandoc kich_ban.rst -o kich_ban.html`.
- Đường dẫn file hiện trong khung kết quả sau khi chạy xong.

- Bỏ tick ô "Mỗi văn bản truyện = 1 thư mục riêng" → quay lại kiểu cũ: mọi thứ nằm ngay trong "Thư mục dự án".
- Để trống cả Tên truyện lẫn Văn bản truyện → dùng `scenes.json` có sẵn ngay trong "Thư mục dự án".

### 1. Test nhanh (không cần TTS/vẽ ảnh/CapCut)

```bat
python make_sample.py
python draft_builder.py --project-dir ..\..\.scratch\sample_project --output-dir ..\..\.scratch\test_draft
python check_draft.py ..\..\.scratch\test_draft\sample_project
```

### 1.5 Chạy trên máy khác (máy RTX 3050 ở nhà)

Code **không phụ thuộc máy** — chỉ cần Python 3.10+ và `pip install -r requirements.txt`.
Nhưng mỗi máy phải chỉnh lại 3 thứ (mở form web rồi sửa, tự lưu):

1. **Thư mục dự án** + **Thư mục xuất draft**: đường dẫn tuyệt đối của máy đó.
2. **Nếu chạy AI để tóm tắt**, phải có model AI trên máy đó:
   - Ollama chạy cùng máy: `http://127.0.0.1:11434/v1`, để trống API key.
   - Ollama chạy ở máy khác trong nhà (LAN): `http://192.168.x.x:11434/v1`, vẫn **không cần key**
     (tool coi `127.x / localhost / 10.x / 192.168.x / 172.16-31.x` là mạng nội bộ).
   - Dịch vụ ngoài (DeepSeek/OpenAI): dán API key.
3. **File giọng mẫu + workflow ComfyUI**: đường dẫn riêng của máy đó.

Không có model AI nào chạy thì phần tóm tắt **tự tắt** và tool chuyển sang chế độ "tự chia
cảnh theo câu" — pipeline vẫn ra draft, chỉ là kịch bản không được viết lại.

### 1.6 Tóm tắt bằng Gemini (chất lượng cao nhất hiện có)

**Cách A — dùng API (tự động, 1 nút Bắt đầu):**
1. Mở mục **Soạn kịch bản bằng AI (LLM)** → bấm nút **Gemini** (tự điền
   `https://generativelanguage.googleapis.com/v1beta/openai` + model `gemini-2.5-flash`).
2. Dán **API key** lấy ở <https://aistudio.google.com/apikey> (dùng chung key với `subtitle-rewriter`).
3. Bật ô **Bật** → **Bắt đầu**. Tool gọi Gemini qua đường OpenAI-compatible nên **không cần cài
   thêm thư viện nào**.

**Cách B — dùng Gemini web, không cần key:**
1. Mở mục LLM → bấm **📋 Copy prompt tóm tắt + mở Gemini** (tool copy prompt đã kèm sẵn truyện vào clipboard).
2. Dán vào `gemini.google.com`, chờ Gemini trả JSON.
3. Copy kết quả → dán vào ô **Dán kết quả JSON của Gemini** → bấm **💾 Lưu kịch bản đã dán**.
4. Tool ghi `scenes.json`/`part_*` vào đúng thư mục truyện + file `kich_ban.rst`, ghi cờ
   `script_source = gemini-web` → lần **Bắt đầu** sau **dùng đúng kịch bản đã dán**, không chia lại.
   Sửa ô truyện thì cờ này tự xoá.

**Ô "Prompt của bạn" (áp dụng cho cả 2 cách):** một dòng yêu cầu riêng được chèn lên **đầu** prompt
(ưu tiên cao nhất), ví dụ:
`Giữ nguyên lời thoại nhân vật; chia đúng 5 phần; kết mỗi phần bằng câu hỏi; thêm hook 3 giây đầu`.
Ô này có tác dụng với cả prompt copy sang Gemini web **và** lời gọi API — để trống thì chỉ dùng quy tắc
mặc định của tool. Lưu ý: yêu cầu trái với định dạng JSON (ví dụ "trả về văn xuôi") sẽ làm tool không
đọc được kết quả.

⚠️ Cả hai cách đều gửi văn bản truyện ra ngoài công ty — **không dán tài liệu nội bộ/khách hàng**.

**Thư viện Python tóm tắt offline (nếu không muốn gửi ra ngoài):**
| Thư viện | Cần model? | Nhận xét |
|---|---|---|
| `sumy` (LexRank/LSA/TextRank) | Không | pip ~1 MB, chạy ngay, tóm tắt **trích lọc** (giữ nguyên câu gốc), tiếng Việt tạm được |
| `pytextrank` | Có (spaCy vi) | Cần `pip install spacy` + model tiếng Việt ~50 MB |
| `transformers` + mT5/BART | Có (1–2 GB) | Chất lượng gần AI thật nhưng máy 8 GB RAM chạy rất chậm, dễ treo |


Ba service local được dò tự động ở cổng chuẩn: GPT-SoVITS `:9880`, ComfyUI `:8188`,
Ollama `:11434` (chỉ dò trên máy đang chạy tool — service ở máy khác thì nhập URL LAN thủ công).

### 2. Chạy thật (trên máy có CapCut PC)

```bat
python draft_builder.py --project-dir D:\truyen\bach-dang --draft-name "Bach Dang 938"
```

Draft sẽ xuất thẳng vào thư mục dự án của CapCut (`%APPDATA%\CapCut\User Data\Projects\Comfy`
hoặc `%APPDATA%\JianyingPro\...\Comfy` — tự động tìm). Chạy CapCut sẽ thấy draft mới.

**Lưu ý:** đóng CapCut (hoặc ít nhất không mở draft đó) khi build, CapCut mới nhận draft.

Tùy chọn:

| Flag | Mặc định | Ý nghĩa |
|---|---|---|
| `--draft-name` | tên thư mục project | Tên hiển thị trong CapCut |
| `--zoom-start` / `--zoom-end` | 1.0 / 1.10 | Zoom đầu/cuối mỗi cảnh (1.10 = zoom-in 10%) |
| `--width` / `--height` / `--fps` | 1080 / 1920 / 30 | Canvas — trên giao diện chọn bằng **Khung hình** preset |
| `--capcut-dir` | tự tìm | Chỉ định thủ công thư mục Comfy |
| `--output-dir` | — | Viết draft vào thư mục test thay vì CapCut |
| `--replace` | tắt | Ghi đè draft trùng tên |

Tool luôn sinh thêm `subtitles.srt` trong thư mục project (timing khớp audio từng micro-giây).

## Các bước sau trong CapCut (hậu kỳ ~2 phút)

1. Mở CapCut → bấm vào draft mới → **Preview** kiểm tra (hình + giọng + zoom).
2. Phụ đề: **Text → Import SRT** → chọn `subtitles.srt` → chọn mẫu chữ.
3. Thêm nhạc nền (BGM) + hiệu ứng âm thanh (SFX).
4. **Export**: 1080×1920, 30fps (hoặc 1080P portrait tùy menu).

## Troubleshooting

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| Draft không hiện trong CapCut | Đóng CapCut lại rồi build; kiểm tra đúng thư mục Comfy; CapCut có thể cần restart để quét draft mới |
| Draft hiện nhưng mở lỗi trắng | **Khớp phiên bản**: `draft_content.json` gắn với version engine CapCut. Báo lại số version CapCut của bạn (Help → About) để calibrate template |
| Ảnh bị cắt/lề trắng | Ảnh source nên đúng 9:16 (1080×1920). Ảnh khác tỉ lệ sẽ bị scale-fit |
| Âm thanh không khớp | Chạy lại `check_draft.py` trên draft; lỗi thường là file wav cũ không trùng scenes.json |
| `Lỗi tìm thư mục CapCut` | Chưa tạo draft nào trong CapCut → mở CapCut tạo 1 dự án dummy rồi đóng; hoặc dùng `--capcut-dir` |

## Calibrate theo phiên bản CapCut

File `draft_content.json` được sinh từ template tương ứng engine Jianying/CapCut
(app ~5.9). Nếu CapCut trên máy của bạn mới/cũ hơn nhiều và draft lỗi:
1. Mở 1 draft bình thường trong CapCut, đóng app.
2. Copy `draft_content.json` + `draft_meta_info.json` của draft đó về gửi lại.
3. So sánh cấu trúc và cập nhật template trong `pyJianYingDraft` (hoặc bản vá ở đây).

## Các phase tiếp theo (chưa build)

- **Phase 2 — Orchestrator + UI**: dán truyện → LLM sinh `scenes.json` → gọi
  GPT-SoVITS API + ComfyUI API (chạy trên máy RTX 3050) → auto chạy Phase 1.
- **Phase 3 — Polish**: nhất quán nhân vật giữa các cảnh (style anchor/LoRA),
  resume khi chạy dở, auto-export MP4 qua `JianyingController` của pyJianYingDraft
  (đã có sẵn, chưa tích hợp).

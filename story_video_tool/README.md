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
- **⬇ Tải về MP4** — sau khi chạy xong: xuất video hoàn chỉnh bằng ffmpeg rồi tự động tải về máy
  (0 phần = 1 file `.mp4`; nhiều phần = 1 file `.zip` chứa tất cả `.mp4`, mỗi phần 1 video).
  File MP4 đã có và mới hơn dữ liệu thì dùng lại ngay, không render lại.
  Giao diện chỉ còn 3 nút này; các chức năng phụ (tạo dự án mẫu, kiểm tra cấu hình, media tạm, chia lại phần)
  vẫn dùng được qua dòng lệnh: `make_sample.py`, `check_draft.py`, `preview_video.py`, `resplit.py`.
- Bật/tắt từng khâu trong phần cấu hình: LLM viết kịch bản, GPT-SoVITS (giọng đọc),
  ComfyUI (vẽ tranh). Khâu nào tắt/thếu dữ liệu thì tự bỏ qua; khâu *Đóng gói draft
  CapCut* luôn chạy nếu đủ `scenes.json` + audio + images.
- Nhật ký chạy trực tiếp, có thanh tiến trình 4 khâu; cấu hình lưu vào `webui_config.json`.
- Nút **🎨 Tạo media tạm** / **🎬 Render MP4 xem trước** (cũ) nay chỉ còn dùng qua dòng lệnh —
  web dùng chung gói **⬇ Tải về MP4**; nếu tắt khâu tạo giọng đọc/vẽ ảnh, tool sẽ tự sinh media tạm khi chạy.
- **Quy trình:** dán truyện + chọn cấu hình ở 3 mục (*Soạn kịch bản* → *Tạo giọng đọc* → *Vẽ tranh*)
  → bấm **▶ Bắt đầu** → xong bấm **⬇ Tải về MP4** để lấy video.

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
| Thời lượng mỗi phần (giây) | Mục tiêu độ dài video (giây) — **ưu tiên số 1, và dùng cả khi KHÔNG chia phần**: AI được yêu cầu viết kịch bản đủ dài (~giây × tốc độ đọc ký tự, ~giây ÷ 6 cảnh); nếu bản đầu ngắn hơn 85% mục tiêu, tool tự yêu cầu AI viết lại đầy đủ hơn (tối đa 2 lần). Đặt `0` = để AI tự quyết theo truyện |
| Tốc độ đọc (ký tự/giây) | Ước lượng để tính ngân sách chữ: tiếng Việt ~13–15, tiếng Anh ~15–17 |

**Chống lệch thời lượng:** sau khi AI viết kịch bản, tool ước tính độ dài = tổng ký tự `text` ÷ tốc độ đọc.
- Ngắn hơn 85% mục tiêu → nhờ AI viết lại đủ số cảnh (tối đa 2 lần).
- Dài hơn 115% mục tiêu → nhờ AI rút gọn (tối đa 2 lần); nếu AI vẫn viết dài, tool **chọn bớt cảnh**:
  nhờ AI chọn các cảnh cần giữ (luôn giữ cảnh đầu + cảnh cuối, sự kiện chính), AI không chọn được thì
  tự bỏ đều cảnh ở giữa. Log ghi `GIAM DO LAI (...): bo N canh -> ~Xs / muc tieu Ts`.
- Nếu sau cùng vẫn lệch, log có dòng `CANH BAO: kich ban ~Xs, dai/ngan hon muc tieu Ts`.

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

### 0.6 Chế độ KHÔNG tạo giọng đọc (SRT khớp trực tiếp với video ảnh AI)

Nếu bạn chỉ cần **ảnh AI + phụ đề SRT** (không lồng tiếng), cứ để **Tạo giọng đọc = tắt**.

- Tool **không tạo file wav** (kể cả wav im lặng). `draft_builder.py` sẽ **ước tính độ dài mỗi cảnh theo
  số ký tự** (`số chữ ÷ tốc độ đọc`, tối thiểu 2 giây) — chính vì vậy **mốc thời gian trong `subtitles.srt`
  khớp đúng với độ dài từng ảnh trong video**, không phụ thuộc audio.
- Muốn cảnh dài/ngắn đều nhau: dùng cờ `--scene-sec <giây>` (cố định mỗi cảnh) khi chạy `draft_builder.py`
  hoặc `preview_video.py`; mặc định (`--scene-sec 0`) là ước tính theo chữ.
- Tốc độ đọc ước lượng lấy từ ô **"Tốc độ đọc (ký tự/giây)"** trong phần chia phần (mặc định 14).
- Draft sinh ra **chỉ có track video** (không có track audio). `check_draft.py` coi việc thiếu track audio
  là cảnh báo (WARNING), không phải lỗi.
- Nếu vẫn còn file wav trong `audio/`, tool **đo wav** và thêm track audio như cũ (tương thích ngược).

### 0.7 Tự chuyển sang Gemini khi dán truyện

Ngay khi bạn **dán văn bản truyện** vào ô "Văn bản truyện", tool tự chọn preset **Gemini**
(chỉ khi bạn chưa tự cấu hình nhà cung cấp khác). Có 2 cách chạy tóm tắt:

1. **Có API key** (aistudio.google.com/apikey, dùng chung với `subtitle-rewriter`): dán key vào ô
   **API Key** rồi bấm **▶ Bắt đầu** — tool gọi Gemini API tóm tắt theo **"Prompt của bạn"** (`prompt_extra`).
2. **Chưa có key**: bấm **📋 Copy prompt tóm tắt + mở Gemini** → dán prompt sang `gemini.google.com` →
   dán JSON kết quả về ô **"Dán kết quả JSON của Gemini"** → bấm **💾 Lưu kịch bản đã dán**.

### 0.8 Chạy 100% tự động (tóm tắt + vẽ ảnh + draft/SRT bằng 1 nút)

Không cần ComfyUI, không cần GPU. Chỉ cần **1 API key Gemini**:

1. Mở mục **Vẽ tranh (API tự động / ComfyUI)** → chọn **Google Imagen** (mặc định).
2. Dán **API key** vào *API key vẽ ảnh* — hoặc để trống để **dùng chung key Gemini ở phần LLM**.
3. Dán truyện + **"Prompt của bạn"** → bấm **▶ Bắt đầu**.

Tool tự chạy trọn chuỗi: **Gemini tóm tắt (theo prompt) → Imagen vẽ từng ảnh theo `prompt` mỗi cảnh →
`draft_builder` dựng video + `subtitles.srt` khớp đúng độ dài từng ảnh** (không tạo giọng đọc).

- Có key → tool **tự bật** bước vẽ ảnh (không cần tick). Không có key → bước vẽ ảnh tự tắt (dùng ảnh tạm
  nếu có) để pipeline vẫn chạy.
- **Model** mặc định `imagen-3.0-generate-002`; nếu tài khoản có model mới hơn (vd `imagen-4.0-generate-001`)
  thì sửa ô **Model vẽ ảnh**. Nguồn **Gemini image / nano banana** dùng model `gemini-2.5-flash-image`
  (cũng key Gemini) — chọn ở ô *Nguồn vẽ ảnh*.
- **Tiến độ & thời gian còn lại**: khi vẽ ảnh, thanh tiến độ hiện `%` và `~s còn lại` (ước tính từ tốc độ
  thực tế), cập nhật sau mỗi ảnh.
- Chọn **OpenAI** nếu muốn dùng `gpt-image-1`/DALL·E (điền API key + model tương ứng, API base `https://api.openai.com/v1`).
- Ảnh lưu ở `<thu muc truyen>\part_XX\images\NN.png` (hoặc `images\NN.png` nếu không chia phần).
- **Chống nghẽn**: ảnh đã có được **bỏ qua** (chạy lại chỉ vẽ ảnh thiếu), tự **retry + backoff** khi gặp
  `429`/`5xx`/lỗi mạng. Ô **Số ảnh vẽ song song** mặc định `1` (tuần tự, an toàn); tăng `2–4` để nhanh hơn
  nếu API key đủ hạn mức (RPM) — tăng quá cao dễ bị `429`.

### 0.9 Học theo "Video mẫu": cách kể chuyện + style ảnh + chuyển động ảnh

Mình đã phân tích video mẫu (`C:\Users\tien1_le\Desktop\StoryVideo_Projects\Video mẫu.mp4`: 5:12, 9:16, ~70 cảnh ngắn)
và chỉnh 3 thứ trong tool cho giống cách làm đó:

1. **Cách kể chuyện** (prompt LLM `SCRIPT_SYSTEM`, áp cho cả API và prompt copy sang Gemini web):
   - Mỗi cảnh chỉ kể **1 hành động**; `text` 1–2 câu ngắn (~12–28 chữ, đọc 4–8 giây) — nhịp nhanh như mẫu.
   - Cảnh 1 là **câu hỏi hook gây sốc** kèm con số/chi tiết bất ngờ.
   - Mỗi cảnh có thêm trường **`headline`** (3–7 chữ, kiểu nhãn: "Ngày được thả tự do",
     "Lấy trộm bộ đồ bạc") — hiện trong `kich_ban.rst` để bạn dùng làm tiêu đề cảnh nếu muốn chèn chữ.
   - `prompt` ảnh chỉ mô tả **nhân vật + hành động + vật quan trọng**, không lặp phong cách (tool tự nối style).

2. **Style ảnh** — ô mới **"Phong cách ảnh (style prompt tiếng Anh)"** trong mục *Vẽ tranh*:
   tự nối vào **sau prompt mỗi cảnh** cho mọi nguồn (Imagen / Gemini image / ComfyUI / OpenAI).
   Mặc định (giống video mẫu): `2D cartoon illustration, thick black ink outlines, hand-drawn comic style,
   flat muted dark teal and brown palette, warm golden yellow highlight on the key object, crosshatch shading,
   single character full body in the centre, vertical 9:16 composition, no text`.
   Để trống = dùng nguyên prompt cảnh.

3. **Chuyển động ảnh** — video mẫu gần như ảnh tĩnh, chỉ **zoom rất chậm (~1%/2 giây)** thay vì zoom mạnh:
   mặc định `Zoom cuối` đổi từ **1.10 → 1.04** (giữ nguyên `Zoom đầu` 1.0). Cấu hình cũ trên máy đã cài vẫn
   giữ giá trị đã lưu — sửa ô **Zoom cuối** thành `1.04` trong form nếu muốn giống mẫu.

Lưu ý: `headline` chỉ có khi kịch bản được tạo bởi LLM (Gemini/API); chế độ tự chia câu không có.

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

#### 1.5.1 Điền 3 đường dẫn cụ thể như thế nào

Mở web → bấm **🧪 Kiểm tra cấu hình** để xem ngay cái nào sai (✔ đúng / ⚠ chạy được nhưng thiếu /
✖ phải sửa trước khi chạy).

| Ô trên form | Điền gì | Ví dụ |
|---|---|---|
| **Thư mục dự án** (thư mục CHA) | Thư mục gốc chứa mọi truyện; mỗi truyện tự sinh thư mục con trong đây | `D:\du-an-video` |
| **Thư mục xuất draft** | Để **trống**: có CapCut PC thì ghi thẳng vào `%APPDATA%\CapCut\User Data\Projects\Comfy`; **máy không cài CapCut cũng không sao** — draft tự lưu vào `<thư mục truyện>\draft\` | `D:\du-an-video\_test_draft` |
| **File mẫu giọng (.wav, ~10 giây)** | 1 file **.wav** trên máy đó, **5–10 giây**, chỉ có **1 người nói**, không nhạc/ồn | `D:\giong\mau-10s.wav` |
| **Câu nói trong file mẫu** | Chép **đúng y nguyên** lời nói trong file wav đó (đúng dấu, đúng từ) | `Xin chào, đây là giọng đọc của tôi.` |
| **Ngôn ngữ câu mẫu** | Ngôn ngữ của câu trên: `vi` / `zh` / `en` / `ja` / `ko` | `vi` |
| **File workflow (API format)** | File `.json` xuất từ ComfyUI bằng **Save (API Format)**. **Không cần sửa tay** — tool tự gắn prompt/seed/tên file vào node `KSampler`, `SaveImage`, `CLIPTextEncode` | `D:\comfy\workflow_api.json` |
| **Service GPT-SoVITS** | Server TTS trên máy đó, mặc định `http://127.0.0.1:9880` | `http://127.0.0.1:9880` |
| **Service ComfyUI** | `http://127.0.0.1:8188` (cổng mặc định của ComfyUI) | `http://127.0.0.1:8188` |

Cách lấy từng thứ:
- **File giọng mẫu**: tự thu bằng điện thoại/mic (1 câu, 5–10s) → lưu `.wav` (hoặc `.mp3` rồi đổi
  bằng ffmpeg: `ffmpeg -i mau.mp3 -ar 32000 -ac 1 mau-10s.wav`). File càng sạch, giọng clone càng giống.
- **Workflow ComfyUI**: dựng workflow SDXL chạy được trong ComfyUI → menu **Workflow → Save (API Format)**
  (nếu chưa thấy mục này: Settings → bật *Dev mode options*) → lưu ra `D:\comfy\workflow_api.json`.
  Không cần đặt `{{PROMPT}}` gì cả; muốn chỉ định node khác thì mới dán tay placeholder.
- **Kiểm tra đường dẫn đúng chưa**: dán thẳng đường dẫn vào ô Address bar của File Explorer, Enter —
  mở được đúng file/thư mục là đúng. Đường dẫn tiếng Việt có dấu vẫn được, nhưng nên dùng thư mục
  không dấu (`D:\du-an-video`) để tránh lỗi font của công cụ ngoài.

Nếu chưa cài GPT-SoVITS/ComfyUI: cứ để **tắt** 2 khâu đó, dùng **Tạo media tạm** để chạy thử toàn
pipeline (draft + MP4) trước, sau đó mới bật dần.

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

Draft sẽ xuất thẳng vào thư mục dự án của CapCut nếu máy có cài (`%APPDATA%\CapCut\User Data\Projects\Comfy`
hoặc `%APPDATA%\JianyingPro\...\Comfy` — tự động tìm). **Máy không cài CapCut PC vẫn chạy bình thường:**
tool tự lưu draft vào `<thư mục truyện>\draft\` (không báo lỗi); muốn đưa vào CapCut sau này thì chép thư mục đó
vào `...\Projects\Comfy`.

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
**Mỗi khối phụ đề = một câu trọn vẹn (15–35 từ), gộp theo dấu chấm/cảm/hỏi — không cắt theo số chữ.**
Khối giữ mốc bắt đầu của khối đầu và mốc kết thúc của khối cuối (= hết cảnh); dấu ba chấm `...` không bị tách
(vì đó là nhịp nghỉ giữa câu cho giọng đọc). Câu ngắn được gộp với câu kế tiếp nếu tổng ≤ 35 từ; chỉ câu quá dài
(> 35 từ) mới bị cắt tại dấu phẩy / trước từ nối. Prompt AI cũng dặn dùng dấu phẩy cho nhịp lấy hơi, `...` trước
chi tiết kịch tính, chỉ đặt dấu chấm khi thật sự hết ý.

**Bản tiếng Anh song song — `subtitles_en.srt`:** khi AI bật (LLM có key), sau bước đóng gói draft tool
tự dịch từng câu phụ đề sang tiếng Anh và ghi `subtitles_en.srt` cạnh `subtitles.srt` (cùng số thứ tự,
cùng mốc thời gian nên import vào CapCut thay thế trực tiếp được). Mỗi phần `part_XX\` có bản riêng.
- Tắt AI → bỏ qua (ghi log `[phu de] Bo qua ban tieng Anh ...`); kịch bản đã là tiếng Anh → không dịch.
- Chỉ dịch lại khi `subtitles.srt` mới hơn `subtitles_en.srt` (có cache); muốn dịch lại thì xoá file cũ.
- Bản dịch do AI viết theo từng cụm câu nên có thể hơi thoáng — mở file sửa tay trước khi import nếu cần.

## Các bước sau trong CapCut (hậu kỳ ~2 phút)

1. Mở CapCut → bấm vào draft mới → **Preview** kiểm tra (hình + giọng + zoom).
2. Phụ đề: **Text → Import SRT** → chọn `subtitles.srt` (bản tiếng Anh: `subtitles_en.srt`) → chọn mẫu chữ.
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

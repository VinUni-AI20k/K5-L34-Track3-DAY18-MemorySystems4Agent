# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Trần Thị Nhài
- MSSV: 2A202603911
- Link repo và commit code đã chạy: https://github.com/chanhochust/K5-L3B-Track3-Day18-TranThiNhai-2A202603911-MemorySystems4Agent — commit `326897f` (bản có bonus B1; bản chỉ phần bắt buộc: `52f8aa7`)
- Môi trường: Python 3.13.2 (venv `.venv`), Windows 11 Home, chế độ offline (`LAB_FORCE_OFFLINE=1`, không API key).
- Cài đặt và chạy (từ root repo):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
python lab/src/benchmark.py --confidence-sweep 2>&1 | Tee-Object lab/results/bonus-b1.txt
```

Kết quả: `check_frozen` OK 39/39; autograder 27 passed; test cá nhân 10 passed (4 test bắt buộc + 6 test bonus B1); toàn bộ `python lab/tools/test_lab.py -q` 57 passed; mọi lệnh thoát mã 0. Bảng benchmark mặc định không đổi so với bản chỉ có phần bắt buộc.

## Thiết kế CP1–CP3

### Ba lớp memory

| Lớp | Nơi cài | Phạm vi sống |
|---|---|---|
| Short-term | `messages` trong [`CompactMemoryManager`](../../lab/src/memory_store.py) | Một thread, trên RAM |
| Compact summary | `summary` trong cùng manager | Một thread, trên RAM |
| Persistent | `User.md` qua [`UserProfileStore`](../../lab/src/memory_store.py) | Theo user, trên đĩa, sống qua instance mới |

Summary không thay được `User.md`: nó gắn với một thread và nằm trên RAM, nên mất khi sang thread mới hoặc tạo instance mới. Ngược lại `User.md` không thay được summary: hồ sơ chỉ giữ fact ổn định theo schema, không giữ diễn biến hội thoại (đang bàn chủ đề gì, vừa hỏi gì). Hai lớp bổ sung cho nhau: summary giữ mạch của một thread dài, `User.md` giữ "con người" của user qua mọi thread.

### Estimator — `estimate_tokens`

`ceil(len(text.strip()) / 4)`, tối thiểu 1 với chuỗi có chữ, chuỗi rỗng/khoảng trắng ra 0. Dùng `ceil` thay vì `//` để "Hi" không ra 0. Cả hai agent và benchmark dùng chung một estimator, nên dù con số tuyệt đối sai thì phép so sánh tương đối vẫn công bằng. Với tiếng Việt, tokenizer BPE thật thường tách các âm tiết có dấu thành nhiều token, nên `len/4` có xu hướng **đánh giá thấp** số token thật; đây là ước lượng chứ không phải hóa đơn API.

### Định dạng hồ sơ — `upsert_fact`, `facts`, `merge_fact`

`User.md` có header `# User profile` và mỗi fact một dòng `- key: value`. Chọn dạng có cấu trúc vì: (1) người đọc được, sửa tay được; (2) `facts()` parse đơn giản bằng regex; (3) đính chính chỉ là ghi đè đúng một dòng, nên câu trả lời không bao giờ chứa giá trị cũ (lưu ghi chú nguyên văn thì "Đà Nẵng" cũ vẫn nằm trong file).

Hai loại field (`_CUMULATIVE`):
- **Ghi đè** (name, location, profession, favorite_drink, …): giá trị mới thắng → đính chính hoạt động.
- **Cộng dồn**: `response_style` giữ 3 câu gần nhất, `interests` giữ 6 mục, bỏ trùng. Lý do: preference được nói rải rác qua nhiều câu. Ở conv-02, câu yếu "giữ câu trả lời gọn" từng ghi đè câu "trả lời ngắn gọn, rõ ý…" của conv-01 và làm mất điểm recall (câu hỏi conv-02 cần "ngắn gọn"). Giới hạn số phần để hồ sơ không phình mãi.

Ghi file bằng `write_bytes(content.encode("utf-8"))` để tránh cp1252 và việc Windows đổi `\n` thành `\r\n` (làm `file_size` lệch byte).

### Trích fact, đính chính và nhiễu — `extract_profile_updates`

Hàm không có state: chỉ đọc một message, trả về fact hiện tại trong message đó; đính chính xảy ra ở bước sau vì `upsert_fact` ghi đè.
- Tách câu, **bỏ câu hỏi** (`_is_question`: kết thúc bằng `?`, có từ hỏi như "gì", "nào", "là ai", "đâu" — trừ "đâu cả" —, hoặc có động từ yêu cầu "nhắc lại", "nhớ lại", "tóm tắt", "kể lại"… ở đầu một mệnh đề — đầu câu hoặc ngay sau `,` `:` `;` — qua `_REQUEST_START`) và **bỏ câu điều kiện** "Nếu…" (`_is_conditional`). Không bắt theo chữ "không" đứng riêng.
- **Nơi ở** (`_extract_location`): lấy địa danh từ `find_known_locations`, xét đoạn văn bản trước địa danh: có dấu hiệu tiêu cực ("không còn ở", "chứ không", "lúc đầu", "trước đó", "đi họp", "công tác"…) trong cửa sổ 30 ký tự thì bỏ; phía sau là "chỉ là nơi", "sang" (dạng "từ X sang") thì bỏ; có dấu hiệu tích cực ("đang ở", "sống ở", "vẫn ở", "chuyển sang", "làm việc ở"…) thì nhận, địa danh hợp lệ cuối cùng thắng. Cửa sổ 30 ký tự tránh việc một từ phủ định ở đầu câu dài "lây" sang địa danh ở cuối câu.
- **Nghề** (`_extract_profession`): mẫu "làm X" / "chuyển sang X" / "là X" với X kết thúc bằng engineer, developer, manager… hoặc nghề tiếng Việt trong danh sách ngắn; bỏ cụm sau "không còn làm"; câu có "đùa" chỉ lấy cụm sau "vẫn là".

Ví dụ thật:

| Câu | Kết quả |
|---|---|
| giờ mình đang ở Huế chứ không còn ở Đà Nẵng | location = Huế |
| Hà Nội chỉ là nơi mình vừa bay ra họp | không ghi |
| Product manager chỉ là câu đùa, nghề của mình vẫn là backend engineer | profession = backend engineer |
| Mình có sống ở Đà Nẵng không? | không ghi (câu hỏi) |
| Nếu sau này mình có nhắc lại Đà Nẵng… thì đừng lấy nó làm nơi ở | không ghi (điều kiện) |

### Compact — `CompactMemoryManager.append`

Kích hoạt khi `estimate(summary) + Σ estimate(messages) > threshold` **và** `len(messages) > keep_messages`; khi đó phần cũ chuyển vào summary, `keep_messages` message cuối được giữ nguyên văn và đúng thứ tự (xử lý riêng `keep = 0` vì `messages[:-0]` là list rỗng). Ngưỡng là điểm kích hoạt, không phải trần cứng.

Summary gồm hai phần, render lại sau mỗi lần compact:
- **Facts**: fact trích từ message cũ, gộp theo key bằng `merge_fact` → đính chính ghi đè được, kích thước bị chặn bởi số field.
- **Gist**: tối đa 6 dòng gần nhất từ `summarize_messages` (ưu tiên câu có fact, còn lại lấy câu đầu cắt ~80 ký tự).

Không chỉ nối summary cũ với mới vì nối mãi thì summary phình ra và mất lợi ích giảm prompt; còn cắt theo độ dài thì fact nói ở đầu (ví dụ tên) bị cắt mất. Tách fact/gist giải quyết cả hai.

### Tách user/thread và bảo vệ đường dẫn

- `path_for` từ chối `user_id` có ký tự ngoài `[A-Za-z0-9_-]` bằng `ValueError`, rồi kiểm tra thêm `path.resolve().is_relative_to(root.resolve())`. Chặn `../`, `..\`, `C:/` (trên Windows `Path(root) / "C:/x"` bỏ qua root). Chọn từ chối thay vì slugify để tránh `a/b` và `a_b` trùng file.
- Advanced dùng key compact `f"{user_id}::{thread_id}"` (`_memory_key`) để hai user dùng chung `thread_id` không trộn lịch sử; `compaction_count(thread_id)` cộng qua mọi key của thread đó. Baseline key session theo `thread_id`.

### Hai agent khác nhau ở đâu

Cả hai dùng chung `answer_from_facts` (trong `memory_store.py`) và cùng `BASELINE_SYSTEM_PROMPT`. **Chỉ khác nguồn fact**: Baseline dựng fact từ lịch sử user trong thread hiện tại; Advanced đọc `profile_store.facts(user_id)` từ `User.md`. Vì cách trả lời giống hệt nhau, chênh lệch trong benchmark phản ánh **phạm vi nhớ**, không phải một agent "khéo trả lời" hơn. Cả hai không bao giờ chép câu hỏi vào response, nên không thể "ăn điểm" recall khi câu hỏi chứa sẵn đáp án.

Thứ tự trong `AdvancedAgent._reply_offline`: trích fact → `upsert_fact` xuống `User.md` → append user vào compact memory → đo prompt (`_estimate_prompt_context_tokens`: system + toàn bộ text `User.md` + summary + recent, message hiện tại đếm đúng một lần) → trả lời → append assistant → cộng counter. Message không có fact thì không ghi file.

## Hai bảng benchmark CP4

Nguồn: [`lab/results/benchmark.txt`](../../lab/results/benchmark.txt).

**Standard** — `conversations.json`: 10 conversation, 101 lượt, 14 câu recall.

| Agent    | Agent tokens only   | Prompt tokens processed   | Cross-session recall   | Response quality   | Memory growth (bytes)   | Compactions   |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline | 2374                | 12348                     | 0.000                  | 1.000              | 0                       | 0             |
| Advanced | 2542                | 23827                     | 1.000                  | 4.950              | 487                     | 0             |

**Long-Context Stress** — `advanced_long_context.json`: 1 conversation, 16 lượt, 3 câu recall.

| Agent    | Agent tokens only   | Prompt tokens processed   | Cross-session recall   | Response quality   | Memory growth (bytes)   | Compactions   |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline | 2776                | 22135                     | 0.000                  | 1.000              | 0                       | 0             |
| Advanced | 2904                | 9971                      | 1.000                  | 4.686              | 544                     | 12            |

**Công thức Response quality (0–5)** — `heuristic_quality` trong `lab/src/benchmark.py`, chỉ chấm câu trả lời recall:

- Độ phủ (tối đa 3): `3 × (số chuỗi kỳ vọng xuất hiện / tổng số chuỗi kỳ vọng)`.
- Độ gọn (tối đa 1): 1 nếu câu trả lời ≤ 200 ký tự, giảm tuyến tính về 0 tại 600 ký tự.
- Không né tránh (tối đa 1): 1 nếu không chứa "chưa có thông tin" / "không biết" / "không nhớ".
- Câu trả lời rỗng = 0; tổng kẹp vào [0, 5]; cột trong bảng là trung bình qua các câu recall.
- Đây là heuristic so khớp chuỗi, không phải đánh giá ngữ nghĩa bởi một LLM thật.

Baseline được đúng **1.000** vì mọi câu recall của nó là "Mình chưa có thông tin…": độ phủ 0 + độ gọn 1 (câu ngắn) + không né tránh 0. Điểm 1 này chỉ phản ánh "ngắn", không có nghĩa Baseline trả lời đúng được phần nào.

**Recall:** chuẩn hóa Unicode NFC + `casefold()` cho cả câu trả lời và chuỗi kỳ vọng; đủ tất cả = 1, một phần = 0.5, không có = 0, danh sách kỳ vọng rỗng = 0.

**Phạm vi đếm và giao thức** (`run_agent_benchmark`, `main`):

- Mỗi conversation nạp vào thread `<id>::train`; ngay sau đó mỗi câu recall dùng một thread mới `<id>::recall::<i>`. Hồ sơ Advanced được giữ giữa các conversation trong cùng suite.
- Agent tokens, Prompt tokens và Compactions cộng qua **mọi** thread của suite, gồm cả thread recall.
- Memory growth = tổng `memory_file_size` của các user (không trùng) sau khi chạy trừ trước khi chạy.
- Mỗi agent ở mỗi suite chạy trong một `tempfile.TemporaryDirectory` riêng (`dataclasses.replace(config, state_dir=...)`), `force_offline=True`; `expected_contains` chỉ được dùng trong hàm chấm.
- Hai lần chạy `python lab/src/benchmark.py` liên tiếp cho output giống hệt nhau từng byte.

## Phân tích và test CP5

### Recall qua instance mới

Advanced đạt 1.000 ở cả hai suite, Baseline 0.000. Baseline vẫn nhớ trong thread dạy (test cá nhân 3 kiểm tra điều này), nhưng giao thức hỏi mỗi câu recall ở một thread **mới chưa có message nào**; session của Baseline key theo `thread_id` nên ở thread mới lịch sử rỗng → không có fact → đúng 0 ở mọi câu. Fact của Advanced nằm trong `User.md` trên đĩa: thread mới hay instance mới đều đọc lại file đó qua `profile_store.facts(user_id)`, nên không phụ thuộc RAM.

### Hội thoại ngắn: Advanced tốn prompt hơn

Ở Standard, prompt Advanced là 23 827 so với 12 348 của Baseline (≈ 1.93 lần), 0 lần compact. Nguyên nhân là "phí profile": lượt nào Advanced cũng mang toàn bộ `User.md` vào context. Cuối suite hồ sơ khoảng 102 token (487 byte); suite có 101 lượt dạy + 14 lượt recall = 115 lượt; chênh lệch 23 827 − 12 348 = 11 479 ≈ 115 × ~100 token. Các thread Standard chỉ khoảng 10 lượt ngắn nên tổng context không bao giờ vượt ngưỡng compact; Advanced phải trả phí profile mà chưa được bù bằng việc nén lịch sử. Advanced bắt đầu có lợi khi phần lịch sử Baseline phải xử lý lại mỗi lượt lớn hơn kích thước `User.md` + summary, tức khi thread đủ dài để vượt ngưỡng và compact. Ngoài ra thread recall của Advanced cũng tốn thêm phí profile, trong khi Baseline ở thread recall gần như không có context.

### Hội thoại dài: compact giảm tải

Ở Stress, prompt Advanced là 9 971 so với 22 135 (≈ 45%, giảm ≈ 55%), với 12 lần compact. Baseline xử lý lại toàn bộ lịch sử ở mỗi lượt, nên lượt thứ n tốn ~n lần độ dài một message và tổng tăng gần theo bình phương số lượt. Advanced sau compact chỉ mang summary có giới hạn (~242 token cuối suite: phần fact bị chặn theo số field, gist tối đa 6 dòng) cộng vài message gần nhất cộng `User.md`, nên mỗi lượt có chi phí gần như hằng số và tổng tăng gần tuyến tính. Recall vẫn 1.0: fact cần thiết không mất vì chúng được ghi vào `User.md` ngay khi nhận message và còn được giữ trong phần Facts của summary; thứ bị bỏ chỉ là chi tiết không phải fact trong phần gist.

### Agent tokens và Prompt tokens

Agent tokens chỉ đếm nội dung user + assistant của từng lượt, một lần duy nhất, nên gần như bằng nhau ở hai agent (2 542 vs 2 374; 2 904 vs 2 776). Advanced cao hơn khoảng 5–7% vì câu trả lời recall có nội dung ("Tên: …. Nơi ở hiện tại: …") dài hơn câu "chưa có thông tin". Prompt tokens đo toàn bộ context model phải đọc ở mỗi lượt (system, profile, summary, lịch sử), nên phản ánh kiến trúc memory và chênh rất lớn. Với API thật, phí input tính theo context gửi lên mỗi request, nên **Prompt tokens gần với chi phí thật hơn**; Agent tokens gần với lượng output và nội dung hội thoại.

### Memory growth

Advanced tăng 487 byte (Standard) và 544 byte (Stress); Baseline 0 vì không ghi đĩa. Đây là chi phí lưu trữ của persistent memory, và cũng là phí prompt mỗi lượt vì `User.md` được đưa vào context. Kích thước tăng theo số field có giá trị và độ dài giá trị: field đơn bị ghi đè nên không tăng thêm, field cộng dồn bị chặn (3 câu style, 6 interests), nên hồ sơ một user có trần. Nếu bỏ giới hạn cộng dồn, hoặc mở rộng schema thêm nhiều loại fact, hồ sơ sẽ tăng dần theo thời gian và kéo prompt mọi lượt tăng theo; với nhiều user, dung lượng đĩa tăng tuyến tính theo số user nhưng prompt mỗi lượt chỉ phụ thuộc hồ sơ của user hiện tại.

### Rủi ro và giới hạn

- **Fact sai trong hồ sơ:** extraction dựa trên từ khóa; địa danh chỉ lấy từ danh sách có sẵn trong `vi_text.py`; nghề tiếng Việt chỉ có một danh sách ngắn. Bắt nhầm một lần thì fact sai nằm trong `User.md` và xuất hiện ở mọi thread cho tới khi user đính chính.
- **Style cộng dồn** không xử lý được khi user đổi ý (từ "ngắn gọn" sang "chi tiết"): cả hai câu cùng nằm trong field.
- **Summary mất thông tin:** gist chỉ giữ 6 dòng, nên chi tiết không phải fact (như các tin tức trong dữ liệu stress) bị mất sau nhiều lần compact.
- **Recall so khớp chuỗi:** câu trả lời liệt kê cả giá trị cũ lẫn mới vẫn được điểm; `answer_from_facts` khi không nhận ra field nào sẽ in **toàn bộ** fact, có thể làm điểm recall đẹp hơn thực tế.
- **Quality heuristic:** phần độ phủ trùng ý với recall nên hai cột tương quan mạnh; phần độ gọn phạt câu trả lời có style dài (4.686 ở Stress so với 4.950 ở Standard), dù câu đó đúng.
- **`user_id` không hợp lệ** (có dấu chấm, khoảng trắng, dấu tiếng Việt) bị `ValueError`; benchmark chỉ dùng `dungct` và `dungct_stress` nên không gặp.
- **Mô phỏng offline:** token chỉ là ước lượng `len/4`, không phải hóa đơn API; response sinh bằng template, không phải LLM; quality không phải đánh giá ngữ nghĩa.

### Bốn test cá nhân — [`test_agents.py`](../../lab/tests/student/test_agents.py)

| Test | Kiểm tra gì | Ca ngoài dataset |
|---|---|---|
| `test_user_markdown_read_write_edit` | Đọc/ghi/sửa, chỉ thay lần đầu, `file_size` khớp byte UTF-8 (nội dung có `\n`), tách user, store mới đọc lại được, chặn ID không an toàn | Minh Khoa, Thu Hà, Quy Nhơn → Vũng Tàu |
| `test_compact_trigger` | Không compact khi chưa vượt ngưỡng; recent giữ nguyên văn và thứ tự; summary ngắn hơn phần bị thay; giữ fact ở **câu thứ hai**; thread khác độc lập | "Hôm nay trời mưa. Mình tên là Khánh Vy." |
| `test_cross_session_recall` | Instance mới vẫn nhớ; Baseline nhớ trong thread nhưng quên ở thread mới; đính chính và nhiễu (công tác, câu đùa); đính chính đảo thứ tự (nơi cũ đứng sau nơi mới); không chép lại câu hỏi | Quốc Bảo, Cần Thơ → Đà Lạt, data engineer |
| `test_compact_reduces_prompt_load_on_long_thread` | Prompt Advanced < 70% Baseline; agent tokens cùng cỡ; vẫn nhớ fact ở message đầu sau compact | Hải Đăng, Quy Nhơn |

Log: [`lab/results/pytest-core.txt`](../../lab/results/pytest-core.txt) (27 passed), [`lab/results/pytest-student.txt`](../../lab/results/pytest-student.txt) (10 passed: 4 test bắt buộc ở trên + 6 test bonus B1 trong `test_bonus.py`).

**Bằng chứng test bắt được lỗi (kiểm thử đột biến, chạy cùng Claude trên bản sao code):**

| Lỗi cố ý | Test fail |
|---|---|
| Ghi text mode (`\r\n`) | Test 1 |
| `edit_text` thay tất cả | Test 1 |
| Bỏ kiểm tra đường dẫn | Test 1 |
| Giữ sai số recent | Test 2 |
| Summary bỏ phần fact | Test 2, 4 |
| Tắt compact | Test 2, 4 |
| Baseline dùng chung session cho mọi thread | Test 3, 4 |
| Advanced không ghi `User.md` | Test 3, 4 |
| Bỏ dấu hiệu "không còn ở" | Test 3 |
| Chép câu hỏi vào response | Test 3 |

Hoàn tác mỗi đột biến thì cả 4 test pass lại.

**Một lỗi đã tìm được, cách sửa và bằng chứng:** `is_question` ban đầu bỏ sót các câu recall dạng "Tóm tắt ngắn về mình: …" và "Sang thread mới rồi, nhắc lại giúp mình…", vì yêu cầu không nằm ở đầu câu và không có dấu `?`. Hậu quả: Advanced coi đó là câu khẳng định, trả "Đã ghi nhận." và mất điểm ở conv-09 và câu Q1 của stress. Cách sửa: nhận động từ yêu cầu ở đầu mệnh đề (đầu câu hoặc ngay sau `,` `:` `;`) và thêm "tóm tắt", nhưng không bắt "tóm tắt" ở giữa mệnh đề để không biến câu fact "…hơn là tóm tắt chung chung" thành câu hỏi. Bằng chứng: toàn bộ 17 câu recall của hai dataset được nhận là câu hỏi và recall của Advanced đạt 1.000 ở cả hai suite.

## Bonus và tự đánh giá

### B1 — Confidence threshold

**Thiết kế:**
- `extract_profile_updates_scored(message, min_score)` trong `memory_store.py` trả về `(giá trị, điểm tin cậy)` cho từng field. `extract_profile_updates` (interface của autograder, vẫn trả `dict[str, str]`) dùng chung nguồn logic `_profile_candidates`, nên hai hàm không lệch nhau.
- Điểm = điểm nền theo field (name 0.95; location, profession, drink, food 0.9; style, pet 0.85; interests 0.8) + 0.05 nếu có dấu hiệu đính chính ("không còn", "giờ mình", "thực ra"…) − 0.5 nếu do dự ("hình như", "chắc là", "có lẽ"…) − 0.6 nếu nói về dự định/tương lai ("sắp chuyển", "sẽ chuyển", "tháng sau"…); kẹp vào [0, 1].
- `AdvancedAgent` chỉ `upsert_fact` khi điểm ≥ `config.confidence_threshold` (mặc định 0.7, đổi qua `PROFILE_CONFIDENCE_THRESHOLD`); fact bị bỏ qua trả về trong key `skipped_facts`. Ứng viên dưới ngưỡng không che mất fact hợp lệ đứng trước trong cùng message.
- Phần Facts của compact summary dùng cùng ngưỡng (`CompactMemoryManager.min_confidence`, mặc định 0.0 = hành vi CP1), để prompt không chứa fact do dự mâu thuẫn với `User.md`. Baseline không đổi.

**Kiểm chứng (`lab/tests/student/test_bonus.py`, 6 test):** xếp hạng điểm câu chắc chắn > câu do dự; **cùng một câu do dự** "Hình như tháng sau mình sẽ chuyển ra Hà Nội." bị bỏ ở ngưỡng 0.7 (hồ sơ vẫn Huế) nhưng ghi đè ở ngưỡng 0.0 (thành Hà Nội); câu đính chính rõ được nhận ở 0.7 và 0.9; câu do dự không che fact chắc chắn trong cùng message; summary không giữ fact do dự; ngưỡng 1.01 không ghi fact nào. Khi cố ý bỏ qua ngưỡng trong agent, 4/6 test bonus fail.

**Quét ngưỡng** — `python lab/src/benchmark.py --confidence-sweep`, log [`lab/results/bonus-b1.txt`](../../lab/results/bonus-b1.txt). Suite "Hedge" là hội thoại tự viết: dạy fact chắc chắn (tên, nơi ở, nghề, đồ uống) rồi đưa câu do dự/dự định cố ghi đè; recall kỳ vọng giá trị chắc chắn.

| Suite               | Threshold   | Cross-session recall   | Skipped facts   | Memory growth (bytes)   |
|---------------------|-------------|------------------------|-----------------|-------------------------|
| Standard            | 0.00        | 1.000                  | 0               | 487                     |
| Standard            | 0.50        | 1.000                  | 0               | 487                     |
| Standard            | 0.70        | 1.000                  | 0               | 487                     |
| Standard            | 0.90        | 0.679                  | 11              | 145                     |
| Standard            | 0.99        | 0.000                  | 21              | 0                       |
| Long-Context Stress | 0.00        | 1.000                  | 0               | 544                     |
| Long-Context Stress | 0.50        | 1.000                  | 0               | 544                     |
| Long-Context Stress | 0.70        | 1.000                  | 0               | 544                     |
| Long-Context Stress | 0.90        | 0.667                  | 5               | 91                      |
| Long-Context Stress | 0.99        | 0.000                  | 13              | 0                       |
| Hedge (tự viết)     | 0.00        | 0.250                  | 0               | 121                     |
| Hedge (tự viết)     | 0.50        | 1.000                  | 3               | 115                     |
| Hedge (tự viết)     | 0.70        | 1.000                  | 3               | 115                     |
| Hedge (tự viết)     | 0.90        | 1.000                  | 3               | 115                     |
| Hedge (tự viết)     | 0.99        | 0.000                  | 7               | 0                       |

**Phân tích trade-off:** Ngưỡng quá thấp để câu do dự ghi đè fact thật. Ở ngưỡng 0.0, ba câu "hình như / có lẽ / chắc là" trong bộ Hedge ghi đè nơi ở, nghề và đồ uống, nên recall chỉ còn **0.250**. Ngưỡng quá cao thì mất cả fact thật. Ở 0.9, recall của Standard còn **0.679** và Stress còn **0.667**, vì style (0.85), pet (0.85) và interests (0.8) có điểm nền dưới ngưỡng. Ở 0.99 không fact nào được ghi, nên recall và memory growth đều bằng 0. Mình chọn **0.7** vì ngưỡng này nằm giữa nhóm câu do dự hoặc dự định (≤ 0.5) và nhóm fact khẳng định (≥ 0.8), lọc được câu chưa chắc chắn mà vẫn giữ recall **1.000** trên cả 3 suite. Test `test_low_confidence_fact_depends_on_threshold` cho thấy điều này trên cùng một câu: ngưỡng 0.7 giữ Huế, ngưỡng 0.0 đổi thành Hà Nội.

Giới hạn: điểm tin cậy là heuristic từ khóa, các con số do mình tự đặt, không phải xác suất thật của model. User nói giảm nhẹ một fact thật ("Chắc là mình đang sống ở Huế." → điểm 0.4) sẽ bị bỏ. Ngược lại, câu do dự không dùng từ khóa trong danh sách vẫn lọt qua và ghi đè hồ sơ.

### Tự đánh giá

- **Điểm bắt buộc (C1–C10): 100 / 100** (đã hoàn thành đủ code CP1–CP4, 27/27 core tests, 4/4 student tests, `check_frozen.py` OK, 2 lần chạy benchmark nhất quán, đầy đủ báo cáo và log).
- **Bonus (B1–B3): 3 / 10** (B1 confidence threshold: 3 / 3 — có ca tin cậy thấp/cao, so sánh trước/sau trên cùng câu, 6 test bonus pass và bảng quét ngưỡng; không thực hiện B2 memory decay và B3 live mode).

## AI, tài liệu tham khảo và khó khăn

**Công cụ AI:** Claude Code (Anthropic), dùng trong VS Code.

*Phần Claude hỗ trợ:* tóm tắt yêu cầu và hướng dẫn từng checkpoint; review code CP1–CP5; sửa một số lỗi trong `memory_store.py` (extraction, nhận diện câu hỏi, gộp fact) và thêm một ca kiểm thử vào test 3; chạy thử câu bẫy và kiểm thử đột biến; tạo log và soạn phần dữ kiện của báo cáo. Ở bonus B1: review code, sửa để phần Facts của compact summary áp cùng ngưỡng tin cậy, thêm một test bonus, chạy lại log và soạn phần dữ kiện mục B1.

*Phần tôi tự làm:* viết code CP1–CP4 và 4 test cá nhân, tự viết các helper trả lời dùng chung; quyết định giữ hay bỏ từng gợi ý; chạy test sau mỗi checkpoint; viết phần thiết kế và phân tích trong báo cáo; tự commit theo từng checkpoint.

**Cách tự kiểm chứng:** chạy autograder và test cá nhân sau mỗi checkpoint; đối chiếu nội dung `User.md` với câu trả lời của agent; chạy thử các câu bẫy trong dữ liệu bằng `python -c`; chạy benchmark hai lần và so sánh output; tự làm hỏng code rồi kiểm tra test fail.

**Tài liệu tham khảo:** `docs/contracts.md`, hướng dẫn trong repo (`student_guide.md`, `RUBRIC.md`, `CHECKPOINTS`, `SUBMISSION.md`), tài liệu Python về `pathlib` và `unicodedata`.

**Khó khăn:** Khó khăn chính là cân bằng giữa việc giữ đủ fact cho câu hỏi recall tiếng Việt đa dạng mà không làm `User.md` phình to hay lưu nhầm câu hỏi/nhiễu; giải pháp là tách câu và bỏ câu hỏi/câu điều kiện, xét dấu hiệu phủ định/nhiễu ngay trước địa danh hoặc nghề trước khi cập nhật `User.md` theo từng field, và ưu tiên câu chứa fact khi nén summary.

**Quyết định tự giải thích được:** (1) summary chia phần Facts (gộp theo key) và Gist (tối đa 6 dòng) để vừa giữ fact cũ qua nhiều lần compact vừa không để summary phình to; (2) `response_style`/`interests` cộng dồn có giới hạn còn các field khác ghi đè, vì preference được nói rải rác trong khi nơi ở/nghề cần đính chính thay hẳn giá trị cũ; (3) hai agent dùng chung `answer_from_facts` và system prompt, chỉ khác nguồn fact, để chênh lệch benchmark phản ánh phạm vi nhớ chứ không phải cách trả lời.

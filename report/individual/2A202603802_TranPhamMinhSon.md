# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- **Họ và tên:** Trần Phạm Minh Sơn
- **MSSV:** `2A202603802`
- **Link repo:** https://github.com/sontpm/K5-L3B-Track3-Day18-TranPhamMinhSon-2A202603802-MemorySystems4Agent
- **Commit nền trước bài làm:** `fab9df1` *(cập nhật lại mã commit mới nhất sau khi push nhánh bài làm)*
- **Môi trường:** Windows, Python `3.13.5`, chạy hoàn toàn offline (`LAB_FORCE_OFFLINE=1`).
- **Lệnh cài đặt và chạy lại từ root repo:**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q
python lab/tools/test_lab.py lab/tests/student -q
python lab/src/benchmark.py
python lab/tools/test_lab.py -q
```

---

## Thiết kế CP1–CP3

Hệ thống được tách rõ thành 3 lớp bộ nhớ trong `lab/src/memory_store.py`, `lab/src/agent_baseline.py` và `lab/src/agent_advanced.py`:

1. **Short-term (Within-thread memory):**
   - `BaselineAgent` (`lab/src/agent_baseline.py`) chỉ giữ lịch sử hội thoại trên RAM trong `self.sessions[thread_id]` (`SessionState`) và bỏ qua `user_id` khi truy xuất. Nhờ vậy Baseline nhớ được thông tin trong cùng một thread nhưng quên hoàn toàn khi sang thread mới, và không bao giờ tạo `User.md` (`memory_file_size() == 0`).
2. **Persistent profile (`User.md`):**
   - `UserProfileStore` (`lab/src/memory_store.py`) ánh xạ mỗi `user_id` tới đúng một file `User.md` dưới `state_dir/profiles/`.
   - Hàm `path_for(user_id)` kiểm tra và từ chối `user_id` rỗng, `.`, `..`, chuỗi chứa `/`, `\`, `:`, `..`, null byte hoặc đường dẫn tuyệt đối bằng `ValueError`; đồng thời xác minh `candidate.resolve().is_relative_to(root_dir.resolve())` để ngăn path traversal. Các ID có ký tự đặc biệt nhưng hợp lệ được chuẩn hóa kèm hash SHA-256 rút gọn (`<slug>_<hash8>`) để tránh hai user khác nhau dùng chung file.
   - Các thao tác CRUD gồm `read_text`, `write_text`, `edit_text` (chỉ thay tối đa 1 lần xuất hiện bằng `replace(..., 1)` và trả `bool`), `file_size`, `read_facts` và `upsert_facts`.
   - Khi cập nhật `User.md`, các field đơn trị (`name`, `location`, `profession`, `favorite_drink`, `favorite_food`, `pet`) được ghi đè bởi giá trị mới nhất; các field tích lũy (`response_style`, `interests`) được gộp có khử trùng lặp qua `_merge_additive_values()` (giới hạn 220 ký tự) để không làm mất đặc trưng cũ khi người dùng bổ sung thêm yêu cầu.
3. **Compact memory (`CompactMemoryManager`):**
   - `estimate_tokens(text)` trả về `0` với chuỗi rỗng/khoảng trắng và `max(1, (len(cleaned) + 3) // 4)` với chuỗi có nội dung. Hàm này được dùng thống nhất cho cả `BaselineAgent`, `AdvancedAgent` và `CompactMemoryManager`.
   - `CompactMemoryManager.append()` cộng thêm tin nhắn mới vào thread. Khi tổng `estimate_tokens(summary) + sum(estimate_tokens(m["content"]))` vượt `threshold_tokens` và số tin nhắn lớn hơn `keep_messages`, các tin nhắn cũ (`messages[:-keep_messages]`) được tách riêng: trích fact ổn định cập nhật vào `_facts` của thread, rút gọn snippet qua `_snippet_for_message()` đưa vào `_notes` (giới hạn tối đa 6 mục gần nhất để summary luôn gọn), tái tạo `summary` qua `_render_summary()`, giữ nguyên danh sách `messages[-keep_messages:]` và tăng `compactions += 1`. Nhờ giữ `_facts` xuyên suốt các lần nén, dữ kiện đầu thread không bị mất sau nhiều lần compact liên tiếp.
4. **Trích xuất fact, lọc câu hỏi/nhiễu và cô lập user:**
   - `extract_profile_updates(message)` tách câu bằng `split_sentences()`, chuẩn hóa Unicode NFC bằng `normalize_text()`, lọc bỏ câu hỏi và câu yêu cầu nhắc lại qua `_is_question_or_meta()`.
   - Với `location` (`_extract_location_from_clause`) và `profession` (`_extract_profession_from_clause`), câu được tách thành từng mệnh đề quanh dấu phẩy và từ nối tương phản (`chứ không còn`, `chứ không phải`, `nhưng thực ra`, `dù trước đó`). Các mệnh đề chứa nhiễu như `"chỉ là nơi đi họp"`, `"công tác"`, `"chỉ là câu đùa"`, `"không còn ở"`, `"không còn làm"` bị bỏ qua trước khi trích fact mới.
   - `AdvancedAgent` cô lập ngữ cảnh compact theo khóa `"{user_id}::{thread_id}"` (`_scope_thread`) và lưu tập scope theo `thread_id` trong `_thread_scopes` để `compaction_count(thread_id)` cộng đúng số lần nén mà không bao giờ rò rỉ dữ liệu giữa hai user dùng trùng `thread_id`.
   - Hàm dùng chung `answer_from_facts()` và `is_recall_question()` đọc lại fact trực tiếp từ `User.md` trên đĩa (`profile_store.read_facts(user_id)`), chỉ trả lời bằng giá trị hiện tại đang lưu, không lặp lại fact cũ sai từ câu hỏi của người dùng.

---

## Hai bảng benchmark CP4

Kết quả chạy thật từ `lab/results/benchmark.txt`:

### Standard Benchmark (`conversations.json`)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|----------|------------------:|------------------------:|---------------------:|-----------------:|----------------------:|------------:|
| Baseline |              2956 |                   13168 |                 0.00 |             1.00 |                     0 |           0 |
| Advanced |              3067 |                   29622 |                 1.00 |             5.00 |                   864 |           0 |

### Long-Context Stress Benchmark (`advanced_long_context.json`)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|----------|------------------:|------------------------:|---------------------:|-----------------:|----------------------:|------------:|
| Baseline |              2599 |                   21799 |                 0.00 |             1.00 |                     0 |           0 |
| Advanced |              2682 |                    9687 |                 1.00 |             5.00 |                   632 |          10 |

### Định nghĩa phép đo và giao thức chạy

- **Chuẩn hóa recall (`recall_points`):** Chuẩn hóa cả `answer` và từng phần tử trong `expected_contains` về Unicode `NFC`, `casefold()` và gộp khoảng trắng. Trả về `1.0` nếu đủ mọi chuỗi kỳ vọng, `0.5` nếu khớp một phần, `0.0` nếu không khớp hoặc `expected` rỗng.
- **Công thức `heuristic_quality(answer, expected)` (thang `0–5`):**
  - Chuỗi rỗng sau trim → `0.0`.
  - Độ phủ dữ kiện (tối đa `3.5`): `3.5 * (số_chuỗi_khớp / len(expected))` (nếu `expected` rỗng thì `0.0`).
  - Độ gọn gàng (tối đa `1.0`): `+1.0` nếu `10 <= len(cleaned) <= 400`, ngược lại `+0.5`.
  - Tính trực tiếp (tối đa `0.5`): `+0.5` nếu câu trả lời không chứa cụm từ từ chối (`"chưa có thông tin"`, `"không biết"`, `"không nhớ"`), ngược lại `0.0`.
  - Kết quả làm tròn trong `[0.0, 5.0]`. *Lưu ý:* đây chỉ là heuristic nhẹ cho chế độ mô phỏng offline, không phải đánh giá ngữ nghĩa hay văn phong của một LLM thật.
- **Phạm vi các chỉ số:**
  - `Agent tokens only`: tổng `estimate_tokens(user) + estimate_tokens(assistant)` trên tất cả training threads và recall threads.
  - `Prompt tokens processed`: tổng ngữ cảnh thực sự nạp vào mỗi lượt (Baseline: toàn bộ lịch sử thread tới thời điểm hiện tại; Advanced: `User.md` + `summary` + `recent messages`, trong đó tin nhắn user hiện tại đã nằm trong `recent` nên chỉ tính đúng 1 lần).
  - `Memory growth (bytes)`: tổng chênh lệch kích thước file `User.md` (`file_size`) của tất cả user trong suite sau trừ trước.
  - `Compactions`: tổng số lần compact trên toàn bộ training threads và recall threads của suite.
- **Tính lặp lại với state sạch:** `benchmark.py` tạo `tempfile.TemporaryDirectory()` riêng cho từng suite (`dataclasses.replace(config, state_dir=Path(tmp_dir), live_mode=False)`), chạy cùng thứ tự hội thoại, tạo thread recall mới cho từng câu hỏi và không truyền `expected_contains` vào agent. Chạy `python lab/src/benchmark.py` hai lần liên tiếp cho kết quả giống hệt nhau (`REPRODUCIBLE=True`).

---

## Phân tích và test CP5

1. **Cross-session recall qua instance mới:** Khi tạo `AdvancedAgent` mới trỏ tới cùng `state_dir`, hàm `_offline_response` đọc trực tiếp từ `User.md` qua `profile_store.read_facts(user_id)`. Do đó mọi thông tin ổn định được lưu từ các phiên trước vẫn được truy xuất chính xác (`1.00` ở cả hai bộ benchmark), trong khi `BaselineAgent` chỉ đạt `0.00` vì mỗi câu recall chạy trên một thread mới.
2. **Đánh đổi chi phí ở hội thoại ngắn (Standard):** Trên `conversations.json` (10 cuộc hội thoại, mỗi cuộc 10–11 lượt ngắn), `Prompt tokens processed` của Advanced là **29,622** so với **13,168** của Baseline (tốn gấp ~2.25 lần). Nguyên nhân là các cuộc hội thoại ngắn chưa vượt ngưỡng `COMPACT_THRESHOLD_TOKENS = 600` (`Compactions = 0`), trong khi Advanced phải nạp thêm nội dung file `User.md` (tăng dần tới 864 bytes) vào prompt ở mọi lượt (kể cả các lượt hỏi đáp thông thường và 14 lượt recall).
3. **Hiệu quả của compact ở hội thoại dài (Long-Context Stress):** Trên `advanced_long_context.json` (16 lượt rất dài), Baseline phải gửi lại toàn bộ lịch sử tăng dần nên tiêu tốn **21,799** prompt tokens. Ngược lại, Advanced kích hoạt **10 lần compact**, chỉ giữ 4 tin nhắn gần nhất cùng summary cô đọng và `User.md`, giúp giảm prompt tokens xuống còn **9,687** (giảm **55.6%**) mà vẫn giữ `Cross-session recall = 1.00`.
4. **Rủi ro bộ nhớ và giới hạn mô phỏng offline:**
   - **Memory growth:** File `User.md` tăng lên 864 bytes (Standard) và 632 bytes (Stress). Nếu không có cơ chế hợp nhất/dọn dẹp (hoặc memory decay), các trường tích lũy như `response_style` và `interests` sẽ tiếp tục phình to qua hàng trăm phiên.
   - **Rủi ro giữ fact sai & mất chi tiết trong summary:** Heuristic regex có thể ghi đè nhầm hoặc bỏ sót cách diễn đạt lạ; khi compact xảy ra, các chi tiết tin tức không thuộc `PROFILE_FIELDS` chỉ còn dạng snippet tóm tắt tối đa 6 dòng gần nhất nên có thể mất chi tiết cụ thể ở phần giữa cuộc hội thoại.
   - **Giới hạn so khớp chuỗi:** `recall_points` chỉ kiểm tra chuỗi kỳ vọng có xuất hiện hay không, không tự phát hiện trường hợp trả lời thừa cả fact cũ lẫn fact mới nếu không có assertion phủ định riêng.
5. **Bốn test cá nhân + test mở rộng (`lab/tests/student/test_agents.py`):**
   - `test_user_markdown_read_write_edit`: kiểm tra tạo mới, đọc, ghi, sửa 1 lần xuất hiện (`edit_text` trả `True`/`False`), `file_size` và tách biệt giữa `alice`/`bob`.
   - `test_compact_trigger`: kiểm tra ngưỡng compact kích hoạt, counter tăng đúng ở thread dài, giữ nguyên 2 recent messages cuối, giữ lại fact `"Minh Sơn"` trong summary và không ảnh hưởng thread khác.
   - `test_cross_session_recall`: đối chứng trực tiếp Baseline quên ở thread mới (`0` bytes) vs Advanced khởi tạo instance mới vẫn nhớ đúng từ `User.md`.
   - `test_compact_reduces_prompt_load_on_long_thread`: so sánh 24 lượt dài, kiểm tra `adv.compaction_count > 0` và `adv.prompt_token_usage < base.prompt_token_usage`.
   - Hai test ngoài dataset (`test_out_of_dataset_correction_and_noise_filtering` và `test_out_of_dataset_user_isolation`): kiểm chứng với user, thành phố (`Cần Thơ` → `Vinh`, nhiễu công tác `Sài Gòn`) và nghề nghiệp mới (`data analyst` → `kỹ sư dữ liệu`, câu đùa `thiết kế đồ họa`), cũng như hai user dùng chung tên thread `shared-thread`.
   - Bằng chứng chạy thật: `lab/results/pytest-core.txt` (**27 passed**), `lab/results/pytest-student.txt` (**6 passed**), `python lab/tools/test_lab.py -q` (**53 passed** gồm cả frozen và infrastructure checks).
6. **Lỗi đã phát hiện và khắc phục trong quá trình làm:**
   - *Lỗi 1 (regex đại từ phân biệt hoa/thường):* Khi viết regex tên bằng `(?:mình|tôi|em)` không có flag bỏ qua hoa/thường (để giữ phân biệt hoa/thường cho tên riêng), câu `"Mình tên là Lan Anh."` đầu câu bị bỏ sót. Đã sửa bằng `_SELF_PRONOUN_RE = r"(?:[Mm]ình|[Tt]ôi|[Ee]m|[Aa]nh|[Cc]hị)"` và `_UPPER_VI` đầy đủ ký tự tiếng Việt có dấu.
   - *Lỗi 2 (câu hỏi có dấu hai chấm làm rò fact rác):* Điều kiện miễn trừ `":" not in s` trong `_is_question_or_meta` làm câu recall `"Nhắc lại giúp mình: tên, món ăn yêu thích và mình nuôi con gì."` bị nhận nhầm là câu khẳng định và ghi `pet = "con gì"` vào `User.md`. Đã sửa bằng cách nhận diện cụ thể các mẫu câu nhắc lại/tóm tắt ở đầu câu (chỉ chừa `"nhắc lại lần cuối"`).
   - *Lỗi 3 (lọc câu đùa ở cấp câu chặn luôn vế sau):* Trong câu `"Thiết kế đồ họa chỉ là câu đùa, mình chuyển sang làm kỹ sư dữ liệu."`, kiểm tra `_META_SKIP_RE` ở cấp toàn câu đã bỏ qua luôn vế khẳng định phía sau. Đã chuyển sang kiểm tra ở cấp mệnh đề trong `_extract_profession_from_clause` và chỉ chặn ở cấp câu đối với các mẫu giả định rõ ràng (`đùa với`, `hay là chuyển sang`). Tất cả các lỗi sau khi sửa đều được kiểm chứng lại qua 27 autograder tests và 6 student tests (pass 100%).

---

## Bonus và tự đánh giá

- **Phần Bonus (B1–B3):** **Không thực hiện** (`0/10`), chỉ tập trung hoàn thiện 100% phần bắt buộc chạy offline không cần API key.
- **Tự đánh giá phần bắt buộc (`100/100`):**

| Mã | Tiêu chí | Điểm tối đa | Tự chấm | Bằng chứng |
|---|---|---:|---:|---|
| C1 | Estimator dùng chung, ổn định | 5 | 5 | `estimate_tokens` trong `lab/src/memory_store.py`, pass `cp1` |
| C2 | CRUD hồ sơ và đường dẫn user | 10 | 10 | `UserProfileStore` (CRUD + path containment + user isolation) |
| C3 | Compact có tác dụng | 15 | 15 | `CompactMemoryManager` + `summarize_messages`, giữ recent & fact cũ |
| C4 | Baseline và counter | 10 | 10 | `BaselineAgent` trong `lab/src/agent_baseline.py`, pass `cp2` |
| C5 | Advanced persistent recall | 15 | 15 | `AdvancedAgent`, đọc lại từ `User.md` sau restart, pass `cp3` |
| C6 | Correction, nhiễu, tách user | 10 | 10 | Xử lý đính chính/nhiễu/câu hỏi, `_scope_thread`, pass `cp3` + out-of-dataset tests |
| C7 | Định nghĩa chỉ số benchmark | 10 | 10 | `recall_points`, `heuristic_quality`, 6 cột đủ phạm vi trong `benchmark.py` |
| C8 | Giao thức benchmark | 10 | 10 | Thread recall riêng từng câu, `TemporaryDirectory`, chạy lại lặp lại |
| C9 | Test cá nhân | 5 | 5 | 6 test có assertion chặt trong `lab/tests/student/test_agents.py` |
| C10 | Báo cáo và bằng chứng | 10 | 10 | Báo cáo này + `lab/results/pytest-core.txt`, `pytest-student.txt`, `benchmark.txt` |
| **Tổng bắt buộc** | | **100** | **100** | |
| **Tổng bonus (B1–B3)** | | **+10** | **0** | Không thực hiện |

---

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI sử dụng:** Trợ lý AI Antigravity hỗ trợ giải thích đề bài, cài đặt môi trường `.venv`, đề xuất cấu trúc tách 3 lớp bộ nhớ, rà soát các edge case regex tiếng Việt (đính chính, câu đùa, câu hỏi có dấu `:`), viết test đối chứng ngoài dataset và biên soạn báo cáo. Toàn bộ code, test và kết quả benchmark đều được chạy kiểm chứng trực tiếp trên máy cá nhân và đối chiếu với `check_frozen.py`.
- **Tài liệu tham khảo:** Các tài liệu trong repo gồm `README.md`, `docs/RULES.md`, `docs/CHECKPOINTS.md`, `docs/contracts.md`, `docs/student_guide.md`, `docs/RUBRIC.md`, `docs/SUBMISSION.md`, cùng `lab/src/vi_text.py` và `lab/tests/autograder/test_lab.py`.
- **Khó khăn và quyết định thiết kế:** Khó khăn lớn nhất ở chế độ offline không dùng LLM là bóc tách ngôn ngữ tự nhiên tiếng Việt khi người dùng viết nhiều vế đính chính, câu hỏi tu từ hoặc câu đùa trong cùng một lượt. Quyết định quan trọng là tách câu thành mệnh đề trước khi lọc nhiễu, phân biệt field đơn trị với field tích lũy (`response_style`, `interests`), và dùng chung `answer_from_facts()` giữa hai agent để bảo đảm cùng quy chuẩn đánh giá mà không lặp logic.

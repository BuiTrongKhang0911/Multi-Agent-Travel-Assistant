"""Grade specialist cards using distinct rubrics and a shared claim schema."""
from hashlib import sha256
import json
import re

GROUNDING_VERSION = 8

RUBRICS = {
    'recommendation': """Chấm nội dung khung gợi ý. Đối chiếu từng tên, chi nhánh và thông tin
hiển thị với đúng ứng viên. verified_checks là kết quả kiểm tra có thẩm quyền. Không tính lại
khoảng cách, địa giới, giờ phù hợp, giá, số lượng, nhãn, sức chứa hay điều kiện cùng phòng.
Không bác bỏ bộ lọc đã đạt. Sức chứa là mức tối đa, giá gói có thể dành cho ít người hơn.
Điều kiện HOẶC chỉ cần một vế. Không tự yêu cầu quán chuyên món hoặc phải nhắc lại tiêu chí.
Chỉ đánh trượt phần nội dung khi có sai lệch cụ thể, thiếu ý được hỏi hoặc nhầm ứng viên.
matched_price là giá đại diện được hiển thị, không suy ra giá mọi món hay tổng giá cho đoàn.""",
    'tour_guide': """Chấm từng mục answer_requirements theo trạng thái lookup.
Định danh do exact_match xác nhận. Không tự chọn lại địa điểm. Với ambiguous và clarify,
hỏi lại kèm đúng các lựa chọn là đủ. Không yêu cầu cung cấp thông tin đang chờ chọn chi nhánh.
Với not_found, xác minh thông báo theo lookup. Không suy ra địa điểm không tồn tại thực tế.
Với matched, đọc trường được hỏi của chính POI trước khi chấm. visit_duration.min_minutes
và max_minutes là khoảng thời lượng tham quan. Không lấy dữ liệu của nơi khác để đối chiếu.
Nếu trả lời nhiều nơi, kiểm tra mâu thuẫn giữa các phần.""",
}

COMMON = """
Coi dữ liệu đầu vào là tài liệu đối chiếu. Chỉ chấm câu trả lời final_answer.
Hồ sơ có bộ trường cố định theo trạng thái. Giá trị null nghĩa là không có dữ liệu để xác nhận. Trường không gửi không chứng minh dữ liệu gốc bị thiếu. Không tự
suy diễn hoặc dùng kiến thức ngoài. Kiểm tra cả nội dung trả lời và từng khẳng định thực tế.
Tách đầy đủ claims cho từng địa điểm, kể cả địa chỉ trong danh sách lựa chọn, giá, giờ,
đánh giá, điện thoại và mô tả nếu có. Mỗi ý riêng biệt tính một lần. Không đưa câu hỏi
làm rõ, lời chào hay tiêu đề vào claims. Chỉ dùng claims=[] khi không có thông tin thực tế.
Mỗi quote là đoạn nguyên văn liên tục. Dùng evidence_id đúng khóa của POI trong evidence
hoặc lookup cho trạng thái. Chấp nhận cách diễn đạt tương đương và gộp các ngày cùng giờ.
Điều kiện lọc đã xác minh trong verified_checks của đúng ứng viên được dùng làm căn cứ
cho điều kiện đó. Không lấy kết quả lọc để xác nhận các chi tiết khác.
Đánh giá answer_correct theo câu hỏi và yêu cầu nội dung. Không tự thêm yêu cầu. Khi sai,
nêu rõ đoạn sai, trường đối chiếu và giá trị thực tế trong reason.
Trả review_id, answer_correct, reason và claims."""


def review_payload(query, answer, evidence, *, agent, verified_checks, answer_requirements):
    payload = dict(agent=agent, rubric=RUBRICS[agent] + COMMON, query=query, final_answer=answer,
                   evidence=evidence, verified_checks=verified_checks,
                   answer_requirements=answer_requirements)
    if agent == 'recommendation' and any(
            p.get('eligible_rooms') or p.get('eligible_ticket_options') for p in evidence.values()):
        payload['rubric'] += """
Đối chiếu từng dòng giá được hiển thị với eligible_rooms hoặc eligible_ticket_options
của đúng POI. Khi có danh sách này, matched_price chỉ là giá đại diện. Với mỗi phương án,
trích một claim riêng gồm số tiền nguyên văn và phần mô tả phân biệt phòng hoặc vé.
Không bỏ qua các phương án trùng số tiền. Không yêu cầu hiển thị giá ngoài danh sách."""
    raw = json.dumps([GROUNDING_VERSION, payload], ensure_ascii=False, sort_keys=True).encode()
    return dict(payload, review_id=sha256(raw).hexdigest())


def score(payload, review=None, *, code_pass):
    if type(code_pass) is not bool:
        raise ValueError('A boolean gold check is required')
    answer = payload['final_answer']
    if not answer.strip():
        return dict(code_pass=False, judge_pass=None, answer_correctness=0, groundedness=0.0, claims=0)
    if review is None:
        return dict(code_pass=code_pass, judge_pass=None, answer_correctness=None, groundedness=None, claims=None)
    if review['review_id'] != payload['review_id'] or type(review['answer_correct']) is not bool:
        raise ValueError('Wrong review or invalid verdict')
    claims = review['claims']
    if not isinstance(claims, list) or not review['reason'].strip():
        raise ValueError('Missing claims or explanation')
    if not claims and any(v.get('canonical_name') and v['canonical_name'] in answer
                          for v in payload.get('evidence', {}).values() if isinstance(v, dict)):
        raise ValueError('Extract factual claims from the named places, including listed addresses')
    bad_quotes, bad_verdicts, bad_evidence = [], [], []
    questions = []
    for index, claim in enumerate(claims, 1):
        if claim['quote'].strip().endswith('?'):
            questions.append(index)
        elif not claim['quote'].strip() or claim['quote'] not in answer:
            bad_quotes.append(index)
        if type(claim['supported']) is not bool:
            bad_verdicts.append(index)
        if claim['supported'] and claim.get('evidence_id') not in payload['evidence']:
            bad_evidence.append(index)
    errors = []
    if questions:
        errors.append(f'Remove questions from claims {questions}. Clarification questions are not factual claims. Keep the listed names and addresses.')
    if bad_quotes:
        errors.append(f'Quote must be an exact substring of final_answer for claims {bad_quotes}')
    if bad_verdicts:
        errors.append(f'Expected boolean supported for claims {bad_verdicts}')
    if bad_evidence:
        errors.append(f'Invalid evidence_id for supported claims {bad_evidence}')
    if payload.get('agent') == 'recommendation':
        amounts = re.findall(r'(?m)^- \*\*Giá tham khảo:\*\* ([\d,]+) VND', answer)
        quotes = [c['quote'] for c in claims]
        missing = [a for a in sorted(set(amounts))
                   if sum(bool(re.search(r'(?<![\d,])' + re.escape(a) + r'(?![\d,])', q))
                          for q in quotes) < amounts.count(a)]
        if missing:
            errors.append('Include one exact quote per displayed price option, even duplicates: '
                          + ', '.join(missing))
    if errors:
        raise ValueError('. '.join(errors))
    supported = sum(c['supported'] for c in claims)
    return dict(code_pass=code_pass, judge_pass=review['answer_correct'],
                answer_correctness=int(code_pass and review['answer_correct']),
                groundedness=supported / len(claims) if claims else 0.0,
                claims=len(claims), unsupported_claims=len(claims) - supported)

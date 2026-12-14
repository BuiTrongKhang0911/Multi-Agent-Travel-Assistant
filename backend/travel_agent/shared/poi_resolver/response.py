from travel_agent.composer.presentation import text
from .retriever import address_of


def clarification(target, matches, vi=True, *, guide=False):
    label = text(target.label())
    if not matches and guide:
        return (f'Cơ sở dữ liệu của tôi chưa có thông tin về “{label}”.' if vi
                else f'My database has no information about “{label}” yet.')
    if not matches:
        return (f'Mình chưa tìm thấy địa điểm khớp với “{label}”.' if vi
                else f'I could not find a place matching “{label}”.')
    action = "tìm hiểu" if guide else "chọn"
    title = (f'Bạn muốn {action} địa điểm nào dưới đây cho “{label}”?' if vi
             else f'Which place did you mean by “{label}”?')
    missing = 'Chưa có địa chỉ' if vi else 'Address unavailable'
    lines = [title, '']
    for poi in matches:
        lines.append(f'- **{text(poi["canonical_name"])}** — {text(address_of(poi) or missing)}')
    return '\n'.join(lines)

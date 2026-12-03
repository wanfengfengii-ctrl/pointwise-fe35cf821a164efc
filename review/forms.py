import re
from dataclasses import dataclass
from urllib.parse import parse_qs


class InvalidReviewForm(ValueError):
    pass


@dataclass(frozen=True)
class OpenRequest:
    item: str | None = None
    review_id: int | None = None
    stoppable: bool = False


@dataclass(frozen=True)
class StopForm:
    review_id: int
    start: int
    end: int


def _fields(value: str) -> dict[str, list[str]]:
    try:
        return parse_qs(value, keep_blank_values=True, strict_parsing=True,
                        max_num_fields=4, errors='strict')
    except (ValueError, UnicodeError) as error:
        raise InvalidReviewForm('表单编码或字段无效') from error


def parse_review_id(value: str) -> int:
    if re.fullmatch(r'[0-9]{1,19}', value) is None:
        raise InvalidReviewForm('对听单号无效')
    number = int(value)
    if not 0 < number <= 2**63 - 1:
        raise InvalidReviewForm('对听单号无效')
    return number


def read_open_request(query: str) -> OpenRequest:
    fields = _fields(query)
    if set(fields) == {'item'} and len(fields['item']) == 1:
        item = fields['item'][0].strip()
        if item and '\x00' not in item:
            return OpenRequest(item=item)
    if set(fields) == {'item', 'stop'} and len(fields['item']) == 1 and len(fields['stop']) == 1:
        item = fields['item'][0].strip()
        if item and '\x00' not in item and fields['stop'][0] == '1':
            return OpenRequest(item=item, stoppable=True)
        raise InvalidReviewForm('止放开单参数无效')
    if set(fields) == {'review'} and len(fields['review']) == 1:
        return OpenRequest(review_id=parse_review_id(fields['review'][0]))
    raise InvalidReviewForm('请指定一个条目号或一张对听单')


def read_close_form(form: bytes) -> int:
    try:
        text = form.decode('utf-8')
    except UnicodeError as error:
        raise InvalidReviewForm('结束表单编码无效') from error
    fields = _fields(text)
    if set(fields) != {'review'} or len(fields['review']) != 1:
        raise InvalidReviewForm('结束表单须指定一张对听单')
    return parse_review_id(fields['review'][0])


def _parse_frame(value: str) -> int:
    if re.fullmatch(r'[0-9]{1,19}', value) is None:
        raise InvalidReviewForm('止放帧号无效')
    return int(value)


def read_stop_form(form: bytes) -> StopForm:
    try:
        text = form.decode('utf-8')
    except UnicodeError as error:
        raise InvalidReviewForm('止放表单编码无效') from error
    fields = _fields(text)
    if set(fields) != {'review', 'start', 'end'} or any(len(values) != 1 for values in fields.values()):
        raise InvalidReviewForm('止放表单须指定对听单与起止帧')
    return StopForm(parse_review_id(fields['review'][0]),
                    _parse_frame(fields['start'][0]), _parse_frame(fields['end'][0]))


def read_stop_query(query: str) -> int:
    fields = _fields(query)
    if set(fields) != {'review'} or len(fields['review']) != 1:
        raise InvalidReviewForm('请指定一张对听单')
    return parse_review_id(fields['review'][0])

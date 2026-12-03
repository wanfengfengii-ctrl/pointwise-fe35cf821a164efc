import struct
from dataclasses import dataclass

from takes.pcm import PcmFormat, PcmMeasure, measure_pcm


class InvalidWav(ValueError):
    pass


@dataclass(frozen=True)
class WavInfo:
    pcm: PcmFormat
    measure: PcmMeasure
    file_size: int
    data_offset: int
    data_size: int


def inspect_wav(content: bytes) -> WavInfo:
    if len(content) < 12 or content[:4] != b'RIFF' or content[8:12] != b'WAVE':
        raise InvalidWav('需要 RIFF/WAVE 文件')
    riff_end = 8 + struct.unpack_from('<I', content, 4)[0]
    if riff_end != len(content):
        raise InvalidWav('RIFF 声明长度与实际文件不一致')

    cursor = 12
    format_fields = None
    payload = None
    while cursor < riff_end:
        if riff_end - cursor < 8:
            raise InvalidWav('WAV 块头不完整')
        name, size = struct.unpack_from('<4sI', content, cursor)
        start = cursor + 8
        end = start + size
        if end > riff_end:
            raise InvalidWav('WAV 块声明的负载超出文件')

        if name == b'fmt ':
            if format_fields is not None or size < 16:
                raise InvalidWav('WAV 格式块缺失字段或重复')
            format_fields = struct.unpack_from('<HHIIHH', content, start)
        elif name == b'data':
            if payload is not None:
                raise InvalidWav('WAV 数据块重复')
            payload = (start, size)

        padded_end = end + size % 2
        if padded_end > riff_end:
            if name != b'data':
                raise InvalidWav('WAV 块缺少对齐字节')
            padded_end = end
        cursor = padded_end

    if format_fields is None or payload is None:
        raise InvalidWav('WAV 必须同时具备格式块和数据块')
    encoding, channels, rate, byte_rate, align, bits = format_fields
    if encoding != 1:
        raise InvalidWav('需要经典整数 PCM 编码')

    pcm = PcmFormat(channels, rate, bits)
    offset, data_size = payload
    try:
        measure = measure_pcm(pcm, block_align=align, byte_rate=byte_rate, payload_size=data_size)
    except ValueError as error:
        raise InvalidWav(str(error)) from error
    return WavInfo(pcm, measure, len(content), offset, data_size)

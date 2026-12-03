from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class PcmFormat:
    channels: int
    sample_rate: int
    sample_bits: int

    @property
    def frame_width(self) -> int:
        return self.channels * (self.sample_bits // 8)


@dataclass(frozen=True)
class PcmMeasure:
    frames: int
    sample_rate: int

    @property
    def seconds(self) -> Fraction:
        return Fraction(self.frames, self.sample_rate)

    def display_seconds(self) -> str:
        whole_ms, remainder = divmod(self.frames * 1000, self.sample_rate)
        if remainder * 2 >= self.sample_rate:
            whole_ms += 1
        seconds, millis = divmod(whole_ms, 1000)
        return f'{seconds}.{millis:03d}'


def measure_pcm(pcm: PcmFormat, *, block_align: int, byte_rate: int, payload_size: int) -> PcmMeasure:
    if pcm.channels < 1 or pcm.sample_rate < 1 or pcm.sample_bits not in (8, 16, 24, 32):
        raise ValueError('PCM 声道数、采样率或采样位宽无效')
    frame_width = pcm.frame_width
    if block_align != frame_width or byte_rate != pcm.sample_rate * frame_width:
        raise ValueError('PCM 帧宽或字节率与采样格式不一致')
    if payload_size <= 0 or payload_size % frame_width:
        raise ValueError('PCM 负载为空或缺少完整采样帧')
    return PcmMeasure(payload_size // frame_width, pcm.sample_rate)

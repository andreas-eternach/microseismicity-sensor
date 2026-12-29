const HEADER_BYTES: usize = 6;
const MAX_SAMPLES: usize = 32;

#[derive(Debug, PartialEq)]
pub struct Packet {
    pub sequence: u16,
    pub samples: Vec<i32>,
}

#[derive(Default)]
pub struct Decoder {
    buffer: Vec<u8>,
}

impl Decoder {
    pub fn push(&mut self, bytes: &[u8]) -> Vec<Packet> {
        self.buffer.extend_from_slice(bytes);
        let mut packets = Vec::new();
        let mut offset = 0;
        while self.buffer.len() - offset >= HEADER_BYTES {
            let data = &self.buffer[offset..];
            if data[0..2] != [0xaa, 0x55] {
                offset += 1;
                continue;
            }
            let sequence = u16::from_le_bytes([data[2], data[3]]);
            let count = u16::from_le_bytes([data[4], data[5]]) as usize;
            if count == 0 || count > MAX_SAMPLES {
                offset += 1;
                continue;
            }
            let size = HEADER_BYTES + (count * 12 + 7) / 8;
            if data.len() < size {
                break;
            }
            let mut bit_buffer = 0u32;
            let mut bit_count = 0;
            let mut index = HEADER_BYTES;
            let mut samples = Vec::with_capacity(count);
            for _ in 0..count {
                while bit_count < 12 {
                    bit_buffer |= (data[index] as u32) << bit_count;
                    index += 1;
                    bit_count += 8;
                }
                let value = (bit_buffer & 0x0fff) as i32;
                samples.push(if value & 0x0800 != 0 { value - 4096 } else { value });
                bit_buffer >>= 12;
                bit_count -= 12;
            }
            packets.push(Packet { sequence, samples });
            offset += size;
        }
        self.buffer.drain(..offset);
        packets
    }

    pub fn has_pending_bytes(&self) -> bool {
        !self.buffer.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_fragmented_and_concatenated_packets() {
        let mut decoder = Decoder::default();
        // 0, 2047, -2048, -1 packed least-significant bits first.
        let packet = [0xaa, 0x55, 0xff, 0xff, 4, 0, 0, 0xf0, 0x7f, 0, 0xf8, 0xff];
        assert!(decoder.push(&packet[..7]).is_empty());
        let mut remainder = packet[7..].to_vec();
        remainder.extend_from_slice(&[0xaa, 0x55, 0, 0, 1, 0, 0x7b, 0]);
        assert_eq!(
            decoder.push(&remainder),
            vec![
                Packet { sequence: 65535, samples: vec![0, 2047, -2048, -1] },
                Packet { sequence: 0, samples: vec![123] },
            ]
        );
        assert!(!decoder.has_pending_bytes());
    }

    #[test]
    fn resynchronizes_after_junk_and_invalid_count() {
        let mut decoder = Decoder::default();
        let packets = decoder.push(&[
            9, 0xaa, 0x55, 0, 0, 33, 0, 0xaa, 0x55, 1, 0, 1, 0, 0xff, 0x0f,
        ]);
        assert_eq!(packets, vec![Packet { sequence: 1, samples: vec![-1] }]);
    }
}

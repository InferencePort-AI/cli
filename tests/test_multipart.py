from email.parser import BytesParser

from ipx.http import encode_multipart


def test_quotes_and_newlines_in_names_cannot_break_the_header():
    body, ctype = encode_multipart({"model": "m"}, {"file": ('say "hi"\r\nX-Evil: 1.mp3', b"data", "audio/mpeg")})
    msg = BytesParser().parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body)
    field, file = msg.get_payload()
    assert field.get_payload() == "m"
    assert file.get_filename() == "say %22hi%22%0D%0AX-Evil: 1.mp3"
    assert file["X-Evil"] is None and file.get_payload(decode=True) == b"data"

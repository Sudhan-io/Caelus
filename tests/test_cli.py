from shamu.cli import create_parser, parse_cli_policy
from shamu.gateway.router import RoutingPolicy


def test_cli_parser_defaults():
    parser = create_parser()
    args = parser.parse_args([])
    assert args.model is None
    assert args.offline is False
    assert args.cloud is False
    assert args.voice is False
    assert args.prompt is None


def test_cli_parser_custom_args():
    parser = create_parser()
    args = parser.parse_args(["--model", "llama3.2:3b", "--offline", "--voice", "--prompt", "Hello"])
    assert args.model == "llama3.2:3b"
    assert args.offline is True
    assert args.voice is True
    assert args.prompt == "Hello"


def test_parse_cli_policy():
    parser = create_parser()
    assert parse_cli_policy(parser.parse_args(["--offline"])) == RoutingPolicy.LOCAL_ONLY
    assert parse_cli_policy(parser.parse_args(["--cloud"])) == RoutingPolicy.CLOUD_ONLY
    assert parse_cli_policy(parser.parse_args([])) == RoutingPolicy.AUTO_FALLBACK


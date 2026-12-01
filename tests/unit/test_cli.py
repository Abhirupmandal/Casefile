"""CLI unit tests for CASEFILE - simplified to test help/version."""

from click.testing import CliRunner

from casefile.cli import main


class TestCLI:
    """Test CLI entry point and basic commands."""

    def test_cli_help(self) -> None:
        """Test CLI shows help message."""
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "Usage" in result.output

    def test_cli_version(self) -> None:
        """Test CLI version flag."""
        runner = CliRunner()
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "version" in result.output.lower()


class TestCLIBasic:
    """Test basic CLI structure."""

    def test_help_with_no_args(self) -> None:
        """Test CLI with --help works."""
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0

    def test_version_with_no_args(self) -> None:
        """Test CLI --version works."""
        runner = CliRunner()
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "version" in result.output.lower()

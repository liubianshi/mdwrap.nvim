import logging
import os
import unittest
from pathlib import Path

import pynvim

logging.disable(logging.CRITICAL)
ROOT = Path(__file__).resolve().parents[2]
RENDER = Path(
    os.environ.get(
        "RENDER_MARKDOWN_PATH",
        Path.home() / ".local/share/nvim/lazy/render-markdown.nvim",
    )
)


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.editor = pynvim.attach(
            "child",
            argv=[
                "nvim",
                "--embed",
                "--headless",
                "--clean",
                "-n",
                "-u",
                str(ROOT / "tests/minimal_init.lua"),
            ],
        )
        self.editor.ui_attach(40, 16, rgb=True)
        self.editor.exec_lua("""
            vim.o.number = false
            vim.o.relativenumber = false
            vim.o.signcolumn = 'no'
            vim.o.foldcolumn = '0'
            vim.o.laststatus = 0
            vim.o.ruler = false
            vim.o.wrap = false
            vim.o.linebreak = true
            vim.o.breakindent = true
            vim.o.showbreak = '>>'
            vim.o.list = true
            vim.o.conceallevel = 3
            vim.o.concealcursor = 'n'
            _G.display_messages = {}
            vim.notify = function(message) table.insert(_G.display_messages, message) end
        """)

    def tearDown(self):
        try:
            self.editor.command("qa!")
        except (EOFError, OSError):
            pass
        self.editor.close()

    def settle(self):
        self.editor.exec_lua("vim.wait(60, function() return false end, 5)")
        self.editor.command("redraw!")

    def source(self, lines):
        self.editor.exec_lua(
            """
            local lines = ...
            vim.api.nvim_buf_set_lines(0, 0, -1, false, lines)
            vim.bo.filetype = 'markdown'
            vim.bo.modified = false
            vim.treesitter.start(0, 'markdown')
        """,
            lines,
        )

    def render(self, lines, width=40, display_options=None):
        self.editor.ui_try_resize(width, 16)
        self.source(lines)
        self.editor.exec_lua(
            """
            _G.render_opts = require('mdwrap.integrations.render_markdown').extend({}, ...)
            _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """,
            display_options or {},
        )
        self.settle()

    def rows(self, count=5, window=0):
        return self.editor.exec_lua(
            """
            local count, window = ...
            local position = vim.api.nvim_win_get_position(window)
            local width = vim.api.nvim_win_get_width(window)
            local rows = {}
            for row = 1, count do
                local cells = {}
                for column = 1, width do
                    cells[#cells + 1] = vim.fn.screenstring(position[1] + row, position[2] + column)
                end
                rows[#rows + 1] = table.concat(cells):gsub(' +$', '')
            end
            return rows
        """,
            count,
            window,
        )

    def marks(self, window=0):
        return self.editor.exec_lua(
            """
            local window = ...
            local buffer = window == 0 and 0 or vim.api.nvim_win_get_buf(window)
            local result = {}
            for name, namespace in pairs(vim.api.nvim_get_namespaces()) do
                if name:match('^mdwrap%.display%.') and (window == 0 or name == 'mdwrap.display.' .. window) then
                    vim.list_extend(result, vim.api.nvim_buf_get_extmarks(buffer, namespace, 0, -1, {details = true}))
                end
            end
            return result
        """,
            window,
        )

    def setup_renderer(self, display_options=None, render_options=None):
        self.editor.exec_lua("vim.opt.runtimepath:append(...)", str(RENDER))
        self.editor.exec_lua(
            """
            local display_options, render_options = ...
            local opts = vim.tbl_deep_extend('force', {
                debounce = 0, render_modes = true,
                anti_conceal = {enabled = true, disabled_modes = {'n'}, above = 0, below = 0},
                win_options = {concealcursor = {rendered = 'n'}},
                heading = {enabled = false}, code = {enabled = false}, sign = {enabled = false},
            }, render_options)
            _G.render_opts = require('mdwrap.integrations.render_markdown').extend(opts, display_options)
            require('render-markdown').setup(_G.render_opts)
            vim.cmd('runtime! plugin/render-markdown.lua')
        """,
            display_options or {},
            render_options or {},
        )

    def snapshot(self):
        return self.editor.exec_lua("""
            return {
                lines = vim.api.nvim_buf_get_lines(0, 0, -1, false),
                tick = vim.api.nvim_buf_get_changedtick(0), modified = vim.bo.modified,
                undo = vim.fn.undotree(), register = vim.fn.getreginfo('a'),
            }
        """)

    def option(self, name):
        return self.editor.eval("&" + name)

    def conceal_aware_wrap(self):
        return self.editor.funcs.has("nvim-0.13") == 1

    def assert_no_legacy_link_marks(self):
        if not self.conceal_aware_wrap():
            return
        self.assertTrue(
            all(
                mark[3].get("conceal") is None
                and mark[3].get("virt_text_pos") != "overlay"
                for mark in self.marks()
            )
        )

    def test_sentence_break_and_no_text_changes(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.funcs.setreg("a", "unchanged")
        before = self.snapshot()
        self.editor.exec_lua("""
            local opts = require('mdwrap.integrations.render_markdown').extend({})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.assertTrue(self.marks())
        self.assertEqual(before, self.snapshot())
        self.editor.exec_lua("for _ = 1, 5 do require('mdwrap.display').refresh() end")
        self.assertEqual(before, self.snapshot())
        self.editor.command("normal! 0gj")
        self.assertEqual(self.editor.current.window.cursor[0], 1)
        self.editor.command('normal! "ayy')
        self.assertEqual(self.editor.funcs.getreg("a"), before["lines"][0] + "\n")
        self.assertGreater(self.editor.funcs.search("Last", "w"), 0)

    def test_pandoc_span_wraps_at_punctuation_inside_brackets(self):
        first = "这类务实合作的一类典型抓手，"
        source = (
            "["
            + first
            + "是在不改动各国国内法的前提下，围绕数据隐私认证搭建合规工具。]"
            + '{custom-style="Hyperlink"}'
        )
        self.editor.command("setlocal conceallevel=0")
        self.render([source], width=40, display_options={"max_width": 36})
        self.assertEqual(self.rows(2), ["[" + first, "是在不改动各国国内法的前提下，"])
        self.assertEqual(list(self.editor.current.buffer), [source])

    def test_pandoc_span_keeps_nested_code_attributes_and_other_links_atomic(self):
        attrs = '{#ref custom-style="a } b"}'
        source = "[甲 `x y` 乙]" + attrs + " [ref] [text](url)"
        items = self.editor.exec_lua(
            """
            local items = require('mdwrap.atoms').atomize_mapped(..., {conceal = false})
            return items
        """,
            source,
        )
        self.assertEqual(
            [
                (item["text"], item["atomic_kind"])
                for item in items
                if item["class"] == "atomic"
            ],
            [
                ("`x y`", "code"),
                (attrs, "attributes"),
                ("[ref]", "link"),
                ("[text](url)", "link"),
            ],
        )

    def test_mapped_conceal_coordinates(self):
        self.source(["**中文** 后文"])
        mapped = self.editor.exec_lua(
            "return require('mdwrap.atoms').atomize_mapped('**中文** 后文')"
        )
        self.assertEqual(
            [item["text"] for item in mapped], ["中", "文", " ", "后", "文"]
        )
        self.assertEqual(
            [(item["sc"], item["ec"]) for item in mapped],
            [(0, 5), (5, 10), (10, 11), (11, 14), (14, 17)],
        )
        self.assertEqual(sum(item["width"] for item in mapped), 9)

    def test_display_wrap_sentence_override_does_not_change_formatter(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        before = self.snapshot()
        self.editor.exec_lua("""
            require('mdwrap').setup({wrap_sentence = false})
            local opts = require('mdwrap.integrations.render_markdown').extend({}, {wrap_sentence = true})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence. Last", "sentence."]
        )
        self.assertFalse(
            self.editor.exec_lua("return require('mdwrap').options.wrap_sentence")
        )
        self.assertEqual(before, self.snapshot())

    def test_display_wrap_sentence_false_overrides_formatter_true(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.exec_lua("""
            require('mdwrap').setup({wrap_sentence = true})
            local opts = require('mdwrap.integrations.render_markdown').extend({}, {wrap_sentence = false})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.assertTrue(
            self.editor.exec_lua("return require('mdwrap').options.wrap_sentence")
        )

    def test_display_wrap_sentence_inherits_formatter_when_omitted(self):
        self.editor.exec_lua("require('mdwrap').setup({wrap_sentence = true})")
        self.render(["First sentence. Second sentence. Last sentence."])
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence. Last", "sentence."]
        )

    def test_display_wrap_sentence_fills_cjk_rows(self):
        self.editor.ui_try_resize(20, 16)
        self.source(["这是第一句。这是第二句。这是第三句。这是第四句。"])
        before = self.snapshot()
        self.editor.exec_lua("""
            local opts = require('mdwrap.integrations.render_markdown').extend({}, {wrap_sentence = true})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(3), ["这是第一句。这是第二", "句。这是第三句。这是", "第四句。"]
        )
        self.assertEqual(before, self.snapshot())

    def test_right_margin_defaults_to_left_columns(self):
        self.editor.command("setlocal number numberwidth=4")
        self.render(["中" * 30], width=20, display_options={"wrap_sentence": True})
        before = self.snapshot()
        self.assertEqual(self.rows(5), ["  1 " + "中" * 6] + ["    " + "中" * 6] * 4)
        self.assertEqual(before, self.snapshot())

    def test_right_margin_explicit_auto_tracks_custom_statuscolumn(self):
        self.editor.command("setlocal number numberwidth=4")
        self.editor.exec_lua("vim.wo.statuscolumn = '  %l  '")
        self.render(
            ["中" * 30],
            width=24,
            display_options={"right_margin": "auto", "wrap_sentence": True},
        )
        offset = self.editor.exec_lua(
            "return vim.fn.getwininfo(vim.api.nvim_get_current_win())[1].textoff"
        )
        self.assertEqual(offset, 5)
        self.assertEqual([row[offset:] for row in self.rows(4)], ["中" * 7] * 4)

    def test_right_margin_fixed_zero_and_reconfiguration(self):
        self.editor.command("setlocal number numberwidth=4")
        self.render(
            ["中" * 30],
            width=20,
            display_options={"right_margin": 2, "wrap_sentence": True},
        )
        self.assertEqual([row[4:] for row in self.rows(4)], ["中" * 7] * 4)
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend(_G.render_opts, {right_margin = 0, wrap_sentence = true})"
        )
        self.settle()
        self.assertEqual([row[4:] for row in self.rows(4)], ["中" * 8] * 3 + ["中" * 6])
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend(_G.render_opts, {wrap_sentence = true})"
        )
        self.settle()
        self.assertEqual([row[4:] for row in self.rows(5)], ["中" * 6] * 5)

    def test_right_margin_with_max_width_and_list_indent(self):
        self.render(
            ["- " + "中" * 18],
            width=40,
            display_options={
                "right_margin": 10,
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        self.assertEqual(self.rows(2), ["- " + "中" * 9, "  " + "中" * 9])
        self.editor.ui_try_resize(28, 16)
        self.settle()
        self.assertEqual(
            self.rows(3), ["- " + "中" * 8, "  " + "中" * 8, "  " + "中" * 2]
        )

    def test_right_margin_exhaustion_clears_old_marks_and_recovers(self):
        self.render(
            ["中" * 30],
            width=32,
            display_options={"right_margin": 16, "wrap_sentence": True},
        )
        self.assertTrue(self.marks())
        self.editor.ui_try_resize(16, 16)
        self.settle()
        self.assertFalse(self.marks())
        self.editor.ui_try_resize(32, 16)
        self.settle()
        self.assertEqual(self.rows(4), ["中" * 8] * 3 + ["中" * 6])

    def test_right_margin_rejects_invalid_values_without_replacing_options(self):
        self.render(
            ["中" * 30],
            width=20,
            display_options={"right_margin": 8, "wrap_sentence": True},
        )
        for value in (-1, 1.5, True, False, "8", "invalid"):
            result = self.editor.exec_lua(
                """
                local ok, message = pcall(require('mdwrap.integrations.render_markdown').extend, {}, {right_margin = ...})
                return {ok, tostring(message)}
            """,
                value,
            )
            self.assertFalse(result[0], value)
            self.assertIn(
                'right_margin must be "auto" or a non-negative integer', result[1]
            )
        self.assertTrue(
            self.editor.exec_lua("""
            for _, value in ipairs({math.huge, -math.huge, 0/0}) do
                if pcall(require('mdwrap.display').configure, {right_margin = value}) then return false end
            end
            require('mdwrap.display').refresh()
            return true
        """)
        )
        self.settle()
        self.assertEqual(self.rows(5), ["中" * 6] * 5)

    def test_right_margin_is_independent_per_window(self):
        self.render(["中" * 50], width=80, display_options={"wrap_sentence": True})
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        active = self.editor.current.window.handle
        self.editor.api.win_set_width(active, 30)
        self.editor.command("setlocal number numberwidth=4")
        self.settle()
        self.assertEqual(self.rows(2, active), ["  1 " + "中" * 11, "    " + "中" * 11])
        width = self.editor.api.win_get_width(original)
        self.assertEqual(self.rows(1, original), ["中" * (width // 2)])

    def test_right_margin_redraw_tracks_left_columns_with_unchanged_text_width(self):
        self.render(["中" * 30], width=24, display_options={"wrap_sentence": True})
        self.assertEqual(self.rows(2), ["中" * 12] * 2)
        self.editor.command("set eventignore=all")
        try:
            self.editor.ui_try_resize(28, 16)
            self.editor.command("setlocal number numberwidth=4")
            self.settle()
            self.settle()
            self.assertEqual([row[4:] for row in self.rows(3)], ["中" * 10] * 3)
        finally:
            self.editor.command("set eventignore=")

    def test_right_margin_preserves_insert_and_visual_breaks(self):
        self.editor.command("setlocal number numberwidth=4")
        self.render(
            ["中" * 30],
            width=24,
            display_options={"insert_mode": "wrap", "wrap_sentence": True},
        )
        before = [(mark[1], mark[2]) for mark in self.marks()]
        for mode in ("i", "v", "V", "\x16"):
            with self.subTest(mode=mode):
                self.editor.input(mode)
                self.settle()
                self.assertEqual([(mark[1], mark[2]) for mark in self.marks()], before)
                self.assertEqual([row[4:] for row in self.rows(3)], ["中" * 8] * 3)
                self.editor.input("\x1bgg0")
                self.settle()

    def test_display_max_width_caps_wide_windows(self):
        self.render(
            ["中" * 30],
            width=40,
            display_options={"max_width": 20, "wrap_sentence": True},
        )
        before = self.snapshot()
        self.assertEqual(self.rows(3), ["中" * 10] * 3)
        self.editor.ui_try_resize(60, 16)
        self.settle()
        self.assertEqual(self.rows(3), ["中" * 10] * 3)
        self.editor.ui_try_resize(16, 16)
        self.settle()
        self.assertEqual(self.rows(4), ["中" * 8] * 3 + ["中" * 6])
        self.assertEqual(before, self.snapshot())

    def test_display_max_width_includes_list_indent(self):
        self.render(
            ["- " + "中" * 18],
            width=40,
            display_options={"max_width": 20, "wrap_sentence": True},
        )
        self.assertEqual(self.rows(2), ["- " + "中" * 9, "  " + "中" * 9])

    def test_display_max_width_120_in_large_window(self):
        self.render(
            ["中" * 150],
            width=180,
            display_options={"max_width": 120, "wrap_sentence": True},
        )
        self.assertEqual(self.rows(3), ["中" * 60] * 2 + ["中" * 30])

    def test_display_max_width_respects_number_column_in_narrow_window(self):
        self.render(
            ["中" * 30],
            width=20,
            display_options={"max_width": 20, "wrap_sentence": True, "right_margin": 0},
        )
        self.editor.command("setlocal number numberwidth=4")
        self.settle()
        self.assertEqual(
            self.rows(4),
            ["  1 " + "中" * 8] + ["    " + "中" * 8] * 2 + ["    " + "中" * 6],
        )

    def test_display_max_width_can_be_removed_without_rewrapping_callbacks(self):
        self.render(
            ["中" * 30],
            width=40,
            display_options={"max_width": 20, "wrap_sentence": True},
        )
        self.assertEqual(self.rows(3), ["中" * 10] * 3)
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend(_G.render_opts, {wrap_sentence = true})"
        )
        self.settle()
        self.assertEqual(self.rows(2), ["中" * 20, "中" * 10])

    def test_display_max_width_rejects_invalid_values(self):
        for width in (0, -1, 2.5, "20", False):
            result = self.editor.exec_lua(
                """
                local width = ...
                local ok, message = pcall(require('mdwrap.integrations.render_markdown').extend, {}, {max_width = width})
                return {ok, tostring(message)}
            """,
                width,
            )
            self.assertFalse(result[0], width)
            self.assertIn("max_width must be a positive integer", result[1])
        self.assertFalse(self.option("wrap"))

    def test_new_adapter_options_restore_formatter_inheritance(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.exec_lua("""
            local adapter = require('mdwrap.integrations.render_markdown')
            local opts = adapter.extend({}, {wrap_sentence = true})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence. Last", "sentence."]
        )
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend({})"
        )
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )

    def test_display_options_can_refresh_without_duplicate_callbacks(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.exec_lua("""
            _G.render_count = 0
            _G.render_opts = require('mdwrap.integrations.render_markdown').extend({
                on = {render = function() _G.render_count = _G.render_count + 1 end},
            })
            _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.assertTrue(
            self.editor.exec_lua("""
            return require('mdwrap.integrations.render_markdown').extend(_G.render_opts, {wrap_sentence = true}) == _G.render_opts
        """)
        )
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence. Last", "sentence."]
        )
        self.editor.exec_lua(
            "_G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertEqual(self.editor.exec_lua("return _G.render_count"), 2)

    def test_concealed_bold_and_source_mapping(self):
        self.render(["**中文句子。** 后面的句子。最后一句。"], width=20)
        self.assertEqual(self.rows(3), ["中文句子。", "后面的句子。", "最后一句。"])

    def test_multiple_paragraphs_keep_concealed_citation_keys_together(self):
        first = "First paragraph stays on its planned screen rows before the concealed paragraph."
        second = "**Concealed paragraph** with @smith2020 and @lee2024 citations keeps every citation key intact while wrapping."
        self.render(
            [first, "", second], width=40, display_options={"wrap_sentence": True}
        )
        rows = self.rows(7)
        self.assertEqual(
            rows,
            [
                "First paragraph stays on its planned",
                "screen rows before the concealed",
                "paragraph.",
                "",
                "Concealed paragraph with @smith2020 and",
                "@lee2024 citations keeps every citation",
                "key intact while wrapping.",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], [first, "", second])

    def test_synthetic_footnote_combines_conceal_and_inline_virt_text(self):
        source = "Footnote wrapping stays aligned[^1] after concealed markup and inline text."
        self.render([source], width=24, display_options={"wrap_sentence": True})
        self.editor.exec_lua(
            """
            local source = ...
            local first, last = source:find('[^1]', 1, true)
            local namespace = vim.api.nvim_create_namespace('display-footnote-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, first - 1, {
                end_col = last, conceal = '',
                virt_text = {{'[1]'}}, virt_text_pos = 'inline',
            })
            require('mdwrap.display').refresh()
        """,
            source,
        )
        self.settle()
        self.assertEqual(
            self.rows(4),
            [
                "Footnote wrapping stays",
                "aligned[1] after",
                "concealed markup and",
                "inline text.",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], [source])

    def test_overlapping_query_and_extmark_conceal_are_deducted_once(self):
        source = "**中文句子。** 后面的句子。最后一句。"
        self.render([source], width=20)
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_create_namespace('display-overlap-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0, {end_col = 2, conceal = ''})
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 17, {end_col = 19, conceal = ''})
            require('mdwrap.display').refresh()
        """)
        self.settle()
        self.assertEqual(self.rows(3), ["中文句子。", "后面的句子。", "最后一句。"])
        self.assertEqual(self.editor.current.buffer[:], [source])

    def test_list_prefix_combines_conceal_and_inline_icon(self):
        source = "- First sentence. Second sentence. Last sentence."
        self.render([source], width=30)
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_create_namespace('display-prefix-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0, {
                end_col = 1, conceal = '',
                virt_text = {{'● '}}, virt_text_pos = 'inline',
            })
            require('mdwrap.display').refresh()
        """)
        self.settle()
        self.assertEqual(
            self.rows(3),
            [
                "●  First sentence.",
                "   Second sentence.",
                "   Last sentence.",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], [source])

    def test_break_before_query_concealed_bold_keeps_display_plan(self):
        self.render(["First sentence. **Second sentence.** Last sentence."], width=24)
        before = self.snapshot()
        self.assertTrue(self.marks())
        self.assertEqual(
            self.rows(3), ["First sentence.", "Second sentence.", "Last sentence."]
        )
        self.settle()
        self.assertEqual(before, self.snapshot())

    def test_break_before_extmark_concealed_prefix_keeps_display_plan(self):
        self.source(["First sentence. ~~Second sentence.~~ Last sentence."])
        self.editor.ui_try_resize(24, 16)
        self.editor.exec_lua("""
            vim.treesitter.query.set('markdown_inline', 'highlights', '')
            local namespace = vim.api.nvim_create_namespace('display-gap-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 16, {end_col = 18, conceal = ''})
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 34, {end_col = 36, conceal = ''})
            local opts = require('mdwrap.integrations.render_markdown').extend({})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertTrue(self.marks())
        self.assertEqual(
            self.rows(3), ["First sentence.", "Second sentence.", "Last sentence."]
        )

    def test_visible_gap_bytes_still_use_native_wrap(self):
        self.source(["First sentence. **Second sentence.** Last sentence."])
        self.editor.ui_try_resize(24, 16)
        self.editor.exec_lua("""
            local original = require('mdwrap.atoms').atomize_mapped
            require('mdwrap.atoms').atomize_mapped = function(...)
                local mapped, hidden = original(...)
                mapped[5].sc = mapped[5].sc + 1
                return mapped, hidden
            end
            local opts = require('mdwrap.integrations.render_markdown').extend({})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertFalse(self.marks())
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    def test_spaces_are_not_normalized(self):
        self.render(["First.   Second.   Third.   Fourth."], width=24)
        self.assertEqual(self.rows(2), ["First.   Second.", "Third.   Fourth."])

    def test_cjk_fallback_stays_inside_window(self):
        self.render(["中" * 15], width=12)
        self.assertEqual(self.rows(3), ["中" * 6, "中" * 6, "中" * 3])

    def test_list_hanging_indent(self):
        self.render(["- First sentence. Second sentence. Last sentence."], width=30)
        self.assertEqual(
            self.rows(3),
            ["- First sentence.", "  Second sentence.", "  Last sentence."],
        )

    def test_list_physical_continuation_keeps_hanging_indent(self):
        for marker, indentation in (("- ", "  "), ("1. ", "   "), ("  - ", "    ")):
            with self.subTest(marker=marker):
                lines = [
                    marker + "one",
                    indentation + "First sentence. Second sentence. Last sentence.",
                ]
                self.render(lines, width=30)
                before = self.snapshot()
                self.assertEqual(
                    self.rows(4),
                    [
                        marker + "one",
                        indentation + "First sentence.",
                        indentation + "Second sentence.",
                        indentation + "Last sentence.",
                    ],
                )
                self.settle()
                self.assertEqual(before, self.snapshot())

    def test_lazy_list_continuation_keeps_hanging_indent(self):
        self.render(
            ["- one", "First sentence. Second sentence. Last sentence."], width=30
        )
        self.assertEqual(
            self.rows(4),
            [
                "- one",
                "First sentence.",
                "  Second sentence.",
                "  Last sentence.",
            ],
        )

    def test_list_continuation_fill_reserves_initial_source_indent(self):
        self.render(
            ["- one", "  " + "中" * 28],
            width=20,
            display_options={"wrap_sentence": True},
        )
        self.assertEqual(self.rows(5), ["- one"] + ["  " + "中" * 9] * 3 + ["  中"])

    def test_conceal_replacement_is_hidden_at_level_three(self):
        self.render(["- First sentence. Second sentence. Last sentence."], width=24)
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_create_namespace('display-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0, {end_col = 1, conceal = '>'})
            require('mdwrap.display').refresh()
        """)
        self.settle()
        self.assertEqual(
            self.rows(3), [" First sentence.", " Second sentence.", " Last sentence."]
        )

    def test_number_column_reduces_available_width(self):
        self.editor.command("setlocal number numberwidth=4")
        self.render(["First sentence. Second sentence. Last sentence."], width=34)
        self.assertEqual(
            [row[4:] for row in self.rows(3)],
            [
                "First sentence.",
                "Second sentence.",
                "Last sentence.",
            ],
        )

    def test_automatic_sign_column_refreshes_without_other_events(self):
        self.editor.command("setlocal signcolumn=auto")
        self.render(["First sentence. Second sentence. Last sentence."], width=34)
        before = self.snapshot()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.editor.exec_lua("""
            _G.sign_namespace = vim.api.nvim_create_namespace('display-sign-test')
            vim.defer_fn(function()
                vim.api.nvim_buf_set_extmark(0, _G.sign_namespace, 0, 0, {sign_text = '!'})
            end, 10)
        """)
        self.settle()
        self.settle()
        self.assertEqual(
            self.rows(3),
            ["! First sentence.", "  Second sentence.", "  Last sentence."],
        )
        self.editor.exec_lua("""
            vim.defer_fn(function()
                vim.api.nvim_buf_clear_namespace(0, _G.sign_namespace, 0, -1)
            end, 10)
        """)
        self.settle()
        self.settle()
        self.assertEqual(
            self.rows(2), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.assertEqual(before, self.snapshot())

    def test_stable_redraw_does_not_replan(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=34)
        self.settle()
        self.editor.exec_lua("""
            local display = require('mdwrap.display')
            local refresh = display.refresh
            _G.refresh_count = 0
            display.refresh = function()
                _G.refresh_count = _G.refresh_count + 1
                return refresh()
            end
        """)
        for _ in range(3):
            self.settle()
        self.assertEqual(self.editor.exec_lua("return _G.refresh_count"), 0)

    def test_variable_continuation_width_uses_native_wrap(self):
        self.editor.command("setlocal number")
        self.editor.command("set cpoptions+=n")
        self.render(["First sentence. Second sentence. Last sentence."], width=34)
        self.assertFalse(self.marks())
        self.assertTrue(self.option("wrap"))

    def test_physical_newlines_and_non_content_blocks(self):
        lines = [
            "First sentence. Second sentence. Last sentence.",
            "Another sentence. Final sentence.",
            "",
            "```",
            "x" * 80,
            "```",
            "",
            "<!-- mdwrap-ignore-line -->",
            "First sentence. Second sentence. Last sentence.",
        ]
        self.render(lines, width=30)
        self.assertEqual(
            self.rows(5),
            [
                "First sentence.",
                "Second sentence.",
                "Last sentence.",
                "Another sentence.",
                "Final sentence.",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], lines)
        self.assertTrue(all(mark[1] < 2 for mark in self.marks()))

    def test_edit_scroll_and_buffer_replacement(self):
        self.render(["First sentence. Second sentence. Last sentence."] * 50, width=30)
        original = self.editor.current.buffer.handle
        before = self.snapshot()
        self.editor.command("normal! Gzt")
        self.settle()
        self.assertTrue(self.marks())
        self.assertTrue(all(mark[1] >= 40 for mark in self.marks()))
        self.assertEqual(before, self.snapshot())
        self.editor.api.buf_set_lines(
            0, 49, 50, False, ["New sentence. Another sentence. Final sentence."]
        )
        self.settle()
        self.assertEqual(
            self.rows(3), ["New sentence.", "Another sentence.", "Final sentence."]
        )
        self.editor.command("enew!")
        self.settle()
        self.assertFalse(self.option("wrap"))
        self.editor.command("bwipeout! #")
        self.settle()
        self.assertFalse(self.editor.api.buf_is_valid(original))

    def test_full_row_reserves_original_boundary_space(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=32)
        self.assertEqual(
            self.rows(2), ["First sentence.", "Second sentence. Last sentence."]
        )

    def test_independent_windows_and_resize(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=80)
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        narrow = self.editor.current.window.handle
        self.editor.api.win_set_width(narrow, 30)
        self.settle()
        self.assertEqual(
            self.rows(3, narrow),
            ["First sentence.", "Second sentence.", "Last sentence."],
        )
        self.assertEqual(
            self.rows(1, original), ["First sentence. Second sentence. Last sentence."]
        )
        self.editor.api.win_set_width(narrow, 40)
        self.settle()
        self.assertEqual(
            self.rows(2, narrow), ["First sentence. Second sentence.", "Last sentence."]
        )
        self.editor.command("close")
        self.settle()
        self.assertEqual(
            self.rows(1), ["First sentence. Second sentence. Last sentence."]
        )

    def test_external_marks_are_measured_in_their_own_window(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=80)
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        narrow = self.editor.current.window.handle
        self.editor.api.win_set_width(narrow, 30)
        self.editor.exec_lua(
            """
            local window = ...
            local namespace = vim.api.nvim_create_namespace('display-test')
            vim.api.nvim__ns_set(namespace, {wins = {window}})
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0, {virt_text = {{'ICON '}}, virt_text_pos = 'inline'})
            require('mdwrap.display').refresh()
        """,
            original,
        )
        self.settle()
        self.assertEqual(
            self.rows(3, narrow),
            ["First sentence.", "Second sentence.", "Last sentence."],
        )
        self.assertEqual(
            self.rows(2, original),
            ["ICON First sentence. Second sentence.", "Last sentence."],
        )

    def test_new_split_does_not_retain_inherited_managed_options(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=80)
        self.editor.command("vsplit")
        self.settle()
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        result = self.editor.exec_lua("""
            local result = {}
            for _, window in ipairs(vim.api.nvim_list_wins()) do
                result[#result + 1] = {vim.wo[window].wrap, vim.wo[window].list, vim.wo[window].showbreak}
            end
            return result
        """)
        self.assertEqual(result, [[False, True, ">>"], [False, True, ">>"]])

    def test_command_line_keeps_preview_during_commands_and_searches(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, "", line])
        screen = self.rows(5)
        before = self.snapshot()
        self.assertTrue(self.marks())
        for key, text, finish in (
            (":", "let g:cmdline_test = 1", "\r"),
            ("/", "Second", "\x1b"),
            ("?", "First", "\r"),
        ):
            with self.subTest(key=key):
                for keys in (key, text):
                    self.editor.input(keys)
                    self.settle()
                    self.assertEqual(self.editor.api.get_mode()["mode"], "c")
                    self.assertTrue(self.option("wrap"))
                    self.assertTrue(self.marks())
                    self.assertEqual(self.rows(5), screen)
                self.editor.input(finish)
                self.settle()
                self.assertEqual(self.editor.api.get_mode()["mode"], "n")
                self.assertEqual(self.rows(5), screen)
        self.assertEqual(self.editor.eval("g:cmdline_test"), 1)
        self.assertEqual(self.snapshot(), before)

    def test_modes_and_option_restoration(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        before = self.snapshot()
        for key in ("R", "gh", "gH", "g\x08"):
            self.editor.input(key)
            self.settle()
            self.assertFalse(self.marks())
            self.assertFalse(self.option("wrap"))
            self.assertTrue(self.option("linebreak"))
            self.assertTrue(self.option("breakindent"))
            self.assertTrue(self.option("list"))
            self.assertEqual(self.option("showbreak"), ">>")
            self.editor.input("\x1b")
            self.settle()
            self.assertTrue(self.marks())
        self.assertEqual(before, self.snapshot())

    def test_visual_modes_keep_all_paragraphs_wrapped(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, "", line, "", line], display_options={"max_width": 24})
        before = self.snapshot()
        screen = self.rows(11)
        marks = self.marks()
        for key in ("v", "V", "\x16"):
            with self.subTest(mode=key):
                self.editor.input(key)
                self.settle()
                self.assertEqual(self.marks(), marks)
                self.assertEqual(self.rows(11), screen)
                self.assertTrue(self.option("wrap"))
                self.assertFalse(self.option("linebreak"))
                self.editor.input("jj")
                self.settle()
                self.assertEqual(self.marks(), marks)
                self.assertEqual(self.rows(11), screen)
                self.editor.input("\x1bgg0")
                self.settle()
        self.assertEqual(before, self.snapshot())

    def test_visual_selection_yanks_source_without_virtual_padding(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, line], display_options={"max_width": 24})
        for keys, expected, kind in (
            (f'v{len(line) - 1}l"ay', line, "v"),
            ('V"ay', line + "\n", "V"),
            ('\x16llj"ay', "Fir\nFir", "\x163"),
        ):
            with self.subTest(selection=keys):
                self.editor.input("gg0" + keys)
                self.settle()
                self.assertEqual(self.editor.funcs.getreg("a"), expected)
                self.assertEqual(self.editor.funcs.getregtype("a"), kind)
                self.assertTrue(self.marks())
        self.assertEqual(self.editor.current.buffer[:], [line, line])
        self.assertFalse(self.editor.current.buffer.options["modified"])

    def test_visual_range_measures_revealed_syntax_in_every_selected_row(self):
        line = "中" * 8 + "**粗**" + "中" * 20
        self.render(
            [line, "", line, "", line],
            display_options={
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        before = self.snapshot()
        original = [(mark[1], mark[2]) for mark in self.marks()]
        self.editor.exec_lua("""
            _G.conceal_rows = {}
            local conceal = require('mdwrap.conceal')
            local gather = conceal.gather
            conceal.gather = function(buffer, first, last, lines, opts)
                _G.conceal_rows[first + 1] = opts.conceal
                return gather(buffer, first, last, lines, opts)
            end
        """)
        self.editor.input("vjj")
        self.settle()
        self.assertEqual([(mark[1], mark[2]) for mark in self.marks()], original)
        self.assertEqual(
            self.editor.exec_lua(
                "return {_G.conceal_rows[1], _G.conceal_rows[3], _G.conceal_rows[5]}"
            ),
            [False, False, True],
        )
        self.assertIn("*", self.rows(7)[0])
        self.assertIn("*", self.rows(7)[4])
        self.editor.input("kk")
        self.settle()
        self.assertEqual(
            self.editor.exec_lua(
                "return {_G.conceal_rows[1], _G.conceal_rows[3], _G.conceal_rows[5]}"
            ),
            [False, True, True],
        )
        self.editor.command("setlocal concealcursor=nv")
        self.settle()
        self.assertNotIn("*", "".join(self.rows(11)))
        self.assertEqual(before, self.snapshot())

    def test_visual_selection_does_not_release_other_windows(self):
        line = "中" * 8 + "**粗**" + "中" * 20
        self.render(
            [line], width=90, display_options={"max_width": 20, "wrap_sentence": True}
        )
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        active = self.editor.current.window.handle
        self.settle()
        inactive_screen = self.rows(5, original)
        inactive_marks = self.marks(original)
        active_columns = [mark[2] for mark in self.marks(active)]
        for key in ("v", "V", "\x16"):
            with self.subTest(mode=key):
                self.editor.input(key)
                self.settle()
                self.assertEqual(self.marks(original), inactive_marks)
                self.assertIn("*", "".join(self.rows(5, original)))
                self.assertEqual(
                    [mark[2] for mark in self.marks(active)], active_columns
                )
                self.assertIn("*", "".join(self.rows(5, active)))
                self.assertTrue(self.editor.api.win_get_option(original, "wrap"))
                self.editor.input("\x1b")
                self.settle()
                self.assertEqual(self.rows(5, original), inactive_screen)

    def test_insert_default_only_releases_active_source_row(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, "", line], display_options={"max_width": 24})
        self.editor.funcs.setreg("a", "unchanged")
        before = self.snapshot()
        self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
        self.editor.input("i")
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {2})
        self.assertTrue(self.option("wrap"))
        self.assertFalse(self.option("linebreak"))
        self.assertFalse(self.option("breakindent"))
        self.assertFalse(self.option("list"))
        self.assertEqual(self.option("showbreak"), "NONE")
        self.assertEqual(self.rows(2), [line[:40], line[40:]])
        self.editor.input("<Down><Down>")
        self.settle()
        self.assertEqual(self.editor.current.window.cursor[0], 3)
        self.assertEqual({mark[1] for mark in self.marks()}, {0})
        self.editor.input("\x1b")
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
        self.assertEqual(before, self.snapshot())

    def test_insert_native_policy_follows_split_focus(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line], width=90, display_options={"max_width": 24})
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        active = self.editor.current.window.handle
        self.editor.api.win_set_width(active, 40)
        self.settle()
        self.editor.input("i")
        self.settle()
        self.assertFalse(self.marks(active))
        self.assertTrue(self.marks(original))
        self.editor.api.set_current_win(original)
        self.settle()
        self.assertTrue(self.editor.eval("mode(1)").startswith("i"))
        self.assertFalse(self.marks(original))
        self.assertTrue(self.marks(active))

    def test_insert_native_tracks_newlines_and_joins_without_touching_other_rows(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, "", line], display_options={"max_width": 24})
        self.editor.command("set backspace=indent,eol,start")
        self.editor.current.window.cursor = (1, 16)
        self.editor.input("i\r")
        self.settle()
        self.assertEqual(
            self.editor.current.buffer[:], [line[:16], line[16:], "", line]
        )
        self.assertEqual(self.editor.current.window.cursor, (2, 0))
        self.assertEqual({mark[1] for mark in self.marks()}, {3})
        self.editor.input("\x08")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], [line, "", line])
        self.assertEqual(self.editor.current.window.cursor, (1, 16))
        self.assertEqual({mark[1] for mark in self.marks()}, {2})

    def test_insert_wrap_preserves_native_fallback_for_unsafe_rows(self):
        line = "First sentence.\tSecond sentence. Last sentence."
        self.render(
            [line, "", line.replace("\t", " ")],
            display_options={
                "insert_mode": "wrap",
                "max_width": 24,
            },
        )
        before = self.snapshot()
        self.editor.input("i")
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {2})
        self.assertTrue(self.option("wrap"))
        self.assertEqual(before, self.snapshot())

    def test_insert_wrap_keeps_current_row_and_recomputes_real_edits(self):
        line = "中" * 30
        self.render(
            [line],
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        self.editor.funcs.setreg("a", "unchanged")
        self.editor.command("set backspace=indent,eol,start")
        self.editor.current.window.cursor = (1, 30)
        self.editor.input("i")
        self.settle()
        self.assertEqual(self.rows(3), ["中" * 10] * 3)
        self.assertTrue(self.marks())
        self.editor.input("新")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], ["中" * 10 + "新" + "中" * 20])
        self.assertEqual(self.editor.current.window.cursor, (1, 33))
        self.assertEqual(
            self.editor.exec_lua("return {vim.fn.screenrow(), vim.fn.screencol()}"),
            [2, 3],
        )
        self.assertTrue(self.marks())
        self.editor.input("\x08")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], [line])
        self.assertEqual(self.editor.current.window.cursor, (1, 30))
        self.editor.input("<Del>")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], ["中" * 29])
        self.editor.input("\r")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], ["中" * 10, "中" * 19])
        self.assertEqual(self.editor.current.window.cursor, (2, 0))
        self.assertTrue(self.marks())
        self.editor.input("\x08")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], ["中" * 29])
        self.assertEqual(self.editor.current.window.cursor, (1, 30))
        self.editor.input("\x1bu")
        self.settle()
        self.assertEqual(self.editor.current.buffer[:], [line])
        self.assertEqual(self.editor.funcs.getreg("a"), "unchanged")
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    def test_insert_wrap_preserves_breaks_when_syntax_becomes_visible(self):
        self.render(
            ["中" * 8 + "**粗**" + "中" * 20],
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        concealed = self.rows(5)
        columns = [mark[2] for mark in self.marks()]
        before = self.snapshot()
        self.assertNotIn("*", "".join(concealed))
        self.editor.input("i")
        self.settle()
        visible = self.rows(5)
        self.assertIn("*", "".join(visible))
        self.assertEqual([mark[2] for mark in self.marks()], columns)
        for _ in range(3):
            self.editor.exec_lua(
                "_G.render_opts.on.render({buf = vim.api.nvim_get_current_buf()})"
            )
            self.settle()
            self.assertEqual([mark[2] for mark in self.marks()], columns)
        self.assertEqual(before, self.snapshot())
        self.editor.input("\x1b")
        self.settle()
        self.assertEqual(self.rows(5), concealed)
        self.assertEqual([mark[2] for mark in self.marks()], columns)
        self.editor.input("i")
        self.settle()
        self.editor.command("setlocal conceallevel=0")
        self.settle()
        self.assertNotEqual([mark[2] for mark in self.marks()], columns)
        self.assertNotEqual(self.rows(5), visible)
        self.editor.command("setlocal conceallevel=3 concealcursor=ni")
        self.settle()
        self.assertEqual(self.rows(5), concealed)

    def test_insert_wrap_replans_after_text_geometry_and_config_changes(self):
        self.render(
            ["中" * 8 + "**粗**" + "中" * 20],
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        original = [mark[2] for mark in self.marks()]
        self.editor.input("i")
        self.settle()
        self.assertEqual([mark[2] for mark in self.marks()], original)
        self.editor.input("新")
        self.settle()
        edited = [mark[2] for mark in self.marks()]
        self.assertNotEqual(edited, original)
        self.editor.ui_try_resize(18, 16)
        self.settle()
        resized = [mark[2] for mark in self.marks()]
        self.assertNotEqual(resized, edited)
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend({}, {insert_mode = 'wrap', max_width = 12})"
        )
        self.settle()
        configured = self.marks()
        self.assertNotEqual([mark[2] for mark in configured], resized)
        self.editor.command("MdwrapDisplay disable")
        self.editor.command("MdwrapDisplay enable")
        self.settle()
        self.assertEqual(
            [mark[2:] for mark in self.marks()], [mark[2:] for mark in configured]
        )
        self.assertEqual(
            self.editor.current.buffer[:], ["新" + "中" * 8 + "**粗**" + "中" * 20]
        )
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    def test_insert_wrap_preserves_breaks_that_previously_needed_no_padding(self):
        self.render(
            ["中" * 20],
            width=20,
            display_options={
                "insert_mode": "wrap",
                "wrap_sentence": True,
            },
        )
        self.editor.exec_lua("""
            _G.inline_namespace = vim.api.nvim_create_namespace('inline-test')
            vim.api.nvim_buf_set_extmark(0, _G.inline_namespace, 0, 0,
                {virt_text = {{'xx'}}, virt_text_pos = 'inline'})
            require('mdwrap.display').request_refresh()
        """)
        self.settle()
        self.assertEqual(self.rows(3), ["xx" + "中" * 9, "中" * 10, "中"])
        self.assertFalse(self.marks())
        self.editor.input("i")
        self.editor.exec_lua("""
            vim.api.nvim_buf_clear_namespace(0, _G.inline_namespace, 0, -1)
            _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf()})
        """)
        self.settle()
        self.assertEqual(self.rows(3), ["中" * 9, "中" * 10, "中"])
        self.assertEqual([mark[2] for mark in self.marks()], [27])
        self.assertEqual(self.editor.current.buffer[:], ["中" * 20])

    def test_insert_wrap_replans_when_preserved_breaks_no_longer_fit(self):
        self.render(
            ["中" * 8 + "**粗**" + "中" * 20],
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        original = [mark[2] for mark in self.marks()]
        self.editor.input("i")
        self.settle()
        self.assertEqual([mark[2] for mark in self.marks()], original)
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_create_namespace('inline-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0,
                {virt_text = {{string.rep('.', 18)}}, virt_text_pos = 'inline'})
            _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf()})
        """)
        self.settle()
        replanned = [mark[2:] for mark in self.marks()]
        self.assertTrue(replanned)
        self.assertNotEqual([mark[0] for mark in replanned], original)
        self.assertEqual(self.rows(1), ["." * 18 + "中"])
        self.editor.command("MdwrapDisplay disable")
        self.editor.command("MdwrapDisplay enable")
        self.settle()
        self.assertEqual([mark[2:] for mark in self.marks()], replanned)
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    def test_insert_wrap_recomputes_list_indent_when_prefix_icon_disappears(self):
        self.render(
            ["- " + "中" * 25],
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        self.editor.exec_lua("""
            _G.inline_namespace = vim.api.nvim_create_namespace('inline-test')
            vim.api.nvim_buf_set_extmark(0, _G.inline_namespace, 0, 0,
                {virt_text = {{'xx'}}, virt_text_pos = 'inline'})
            require('mdwrap.display').request_refresh()
        """)
        self.settle()
        columns = [mark[2] for mark in self.marks()]
        self.assertEqual(self.rows(2), ["xx- " + "中" * 8, "    " + "中" * 8])
        self.editor.input("i")
        self.editor.exec_lua("""
            vim.api.nvim_buf_clear_namespace(0, _G.inline_namespace, 0, -1)
            _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf()})
        """)
        self.settle()
        self.assertEqual([mark[2] for mark in self.marks()], columns)
        self.assertEqual(self.rows(2), ["- " + "中" * 8, "  " + "中" * 8])

    def test_insert_wrap_inactive_window_keeps_concealed_widths(self):
        self.render(
            ["中" * 8 + "**粗**" + "中" * 20],
            width=90,
            display_options={
                "insert_mode": "wrap",
                "max_width": 20,
                "wrap_sentence": True,
            },
        )
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        active = self.editor.current.window.handle
        self.editor.api.win_set_width(active, 40)
        self.editor.command("setlocal concealcursor=")
        self.editor.api.win_set_option(original, "concealcursor", "")
        self.settle()
        before = self.rows(5, original)
        self.editor.input("i")
        self.settle()
        self.assertIn("*", "".join(self.rows(5, active)))
        self.assertNotIn("*", "".join(self.rows(5, original)))
        self.assertEqual(self.rows(5, original), before)
        self.assertTrue(self.marks(active))
        self.assertTrue(self.marks(original))

    def test_insert_policy_can_change_and_reset_without_reconfiguring_renderer(self):
        self.render(
            ["中" * 30], display_options={"insert_mode": "wrap", "max_width": 20}
        )
        self.editor.input("i")
        self.settle()
        self.assertTrue(self.marks())
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend(_G.render_opts, {insert_mode = 'native'})"
        )
        self.settle()
        self.assertFalse(self.marks())
        self.assertTrue(self.option("wrap"))
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend({}, {insert_mode = 'wrap', max_width = 20})"
        )
        self.settle()
        self.assertTrue(self.marks())
        self.editor.exec_lua(
            "require('mdwrap.integrations.render_markdown').extend({})"
        )
        self.settle()
        self.assertFalse(self.marks())

    def test_insert_policy_rejects_invalid_values_without_changing_configuration(self):
        self.render(
            ["中" * 30], display_options={"insert_mode": "wrap", "max_width": 20}
        )
        self.editor.input("i")
        self.settle()
        for policy in (False, True, 0, "", "all", {}):
            result = self.editor.exec_lua(
                """
                local policy = ...
                local ok, message = pcall(require('mdwrap.integrations.render_markdown').extend, {}, {insert_mode = policy})
                return {ok, tostring(message)}
            """,
                policy,
            )
            self.assertFalse(result[0], policy)
            self.assertIn('insert_mode must be "native" or "wrap"', result[1])
            self.settle()
            self.assertTrue(self.marks())

    def test_insert_completion_changes_refresh_without_cursor_event(self):
        self.render(
            ["one two three four five six seven eight nine ten eleven twelve"],
            display_options={
                "insert_mode": "wrap",
                "max_width": 24,
                "wrap_sentence": True,
            },
        )
        self.editor.command("set completeopt=menuone,noinsert,noselect")
        self.editor.current.window.cursor = (1, 3)
        self.editor.input("i")
        self.settle()
        self.editor.exec_lua("vim.fn.complete(1, {'replacement', 'anotherword'})")
        self.settle()
        self.assertEqual(self.editor.funcs.pumvisible(), 1)
        before = [(mark[1], mark[2]) for mark in self.marks()]
        self.editor.exec_lua("""
            vim.api.nvim_clear_autocmds({group = 'MdwrapDisplay', event = 'CursorMovedI'})
            _G.completion_changes = 0
            vim.api.nvim_create_autocmd('TextChangedP', {
                callback = function() _G.completion_changes = _G.completion_changes + 1 end,
            })
        """)
        self.editor.input("<C-n>")
        self.settle()
        self.assertTrue(self.editor.eval("mode(1)").startswith("i"))
        self.assertGreater(self.editor.exec_lua("return _G.completion_changes"), 0)
        self.assertTrue(self.editor.current.buffer[0].startswith("replacement "))
        self.assertNotEqual([(mark[1], mark[2]) for mark in self.marks()], before)
        self.assertTrue(self.option("wrap"))

    def test_transient_renderer_clear_preserves_managed_window_state(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        before = self.marks()
        result = self.editor.exec_lua("""
            _G.display_option_writes = {}
            local setter = vim.api.nvim_set_option_value
            vim.api.nvim_set_option_value = function(name, value, opts)
                _G.display_option_writes[#_G.display_option_writes + 1] = {name, value}
                return setter(name, value, opts)
            end
            _G.original_clear_called = false
            local opts = require('mdwrap.integrations.render_markdown').extend({
                on = {clear = function() _G.original_clear_called = true end},
            })
            local context = {buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()}
            opts.on.clear(context)
            local retained = vim.wo.wrap
            opts.on.render(context)
            return {_G.original_clear_called, retained}
        """)
        self.settle()
        self.assertEqual(result, [True, True])
        self.assertEqual(self.editor.exec_lua("return _G.display_option_writes"), [])
        self.assertEqual(self.marks(), before)

    def test_insert_clear_and_disable_restore_options(self):
        line = "First sentence. Second sentence. Last sentence."
        self.render([line, "", line])
        self.editor.input("i")
        self.settle()
        self.assertTrue(self.marks())
        self.editor.exec_lua(
            "_G.render_opts.on.clear({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.editor.exec_lua(
            "_G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertTrue(self.marks())
        self.editor.command("MdwrapDisplay disable")
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))

    def test_clear_and_buffer_toggle(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.editor.command("MdwrapDisplay")
        self.settle()
        self.assertTrue(self.marks())
        self.editor.exec_lua(
            "_G.render_opts.on.clear({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))

    def test_command_without_integration_explains_setup(self):
        self.editor.command("MdwrapDisplay enable")
        messages = self.editor.exec_lua("return _G.display_messages")
        self.assertEqual(len(messages), 1)
        self.assertIn("render-markdown.setup", messages[0])
        self.assertFalse(self.option("wrap"))

    def test_enable_before_first_render_waits_for_callback(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        before = self.snapshot()
        self.editor.exec_lua(
            "_G.render_opts = require('mdwrap.integrations.render_markdown').extend({})"
        )
        self.editor.command("MdwrapDisplay enable")
        self.settle()
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.editor.exec_lua(
            "_G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertTrue(self.marks())
        self.assertTrue(self.option("wrap"))
        self.assertEqual(before, self.snapshot())

    def test_disable_before_first_render_survives_callback(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.exec_lua(
            "_G.render_opts = require('mdwrap.integrations.render_markdown').extend({})"
        )
        self.editor.command("MdwrapDisplay disable")
        self.editor.exec_lua(
            "_G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})"
        )
        self.settle()
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.editor.command("MdwrapDisplay toggle")
        self.settle()
        self.assertTrue(self.marks())

    def test_user_option_changes_survive_disable(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command("setlocal showbreak=NEW")
        self.settle()
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertEqual(self.option("showbreak"), "NEW")

    def test_explicit_managed_values_survive_disable(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command(
            "setlocal wrap nolinebreak nobreakindent nolist showbreak=NONE"
        )
        self.settle()
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertTrue(self.option("wrap"))
        self.assertFalse(self.option("linebreak"))
        self.assertFalse(self.option("breakindent"))
        self.assertFalse(self.option("list"))
        self.assertEqual(self.option("showbreak"), "NONE")

    def test_global_only_option_changes_do_not_replace_saved_local_values(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command(
            "setglobal wrap nolinebreak nobreakindent nolist showbreak=NONE"
        )
        self.settle()
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertFalse(self.option("wrap"))
        self.assertTrue(self.option("linebreak"))
        self.assertTrue(self.option("breakindent"))
        self.assertTrue(self.option("list"))
        self.assertEqual(
            self.editor.api.get_option_value("showbreak", {"scope": "local", "win": 0}),
            "",
        )

    def test_explicit_option_changes_are_saved_in_the_target_window(self):
        self.render(["First sentence. Second sentence. Last sentence."], width=80)
        original = self.editor.current.window.handle
        self.editor.command("vsplit")
        self.settle()
        self.editor.api.set_option_value(
            "wrap", True, {"win": original, "scope": "local"}
        )
        self.settle()
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertTrue(
            self.editor.api.get_option_value(
                "wrap", {"win": original, "scope": "local"}
            )
        )
        self.assertFalse(self.option("wrap"))

    def test_global_local_option_inheritance_is_restored(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command("setglobal showbreak=GLOBAL")
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertEqual(self.option("showbreak"), "GLOBAL")
        self.assertEqual(
            self.editor.exec_lua(
                "return vim.api.nvim_get_option_value('showbreak', {scope = 'local', win = 0})"
            ),
            "",
        )

    def test_acquiring_options_preserves_global_defaults(self):
        defaults = self.editor.exec_lua("""
            local result = {}
            for _, name in ipairs({'wrap', 'linebreak', 'breakindent', 'showbreak', 'list'}) do
                result[name] = vim.api.nvim_get_option_value(name, {scope = 'global'})
            end
            return result
        """)
        self.render(["First sentence. Second sentence. Last sentence."])
        for name, value in defaults.items():
            with self.subTest(name=name):
                self.assertEqual(
                    self.editor.api.get_option_value(name, {"scope": "global"}), value
                )

    def test_restoring_options_preserves_distinct_global_and_local_values(self):
        self.editor.command("setglobal wrap")
        self.editor.command("setlocal nowrap")
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertTrue(self.editor.api.get_option_value("wrap", {"scope": "global"}))
        self.assertFalse(self.option("wrap"))

    def test_new_tab_option_repair_preserves_global_defaults(self):
        self.render(["First sentence. Second sentence. Last sentence."])
        self.editor.command("tabnew")
        self.settle()
        self.assertFalse(self.editor.api.get_option_value("wrap", {"scope": "global"}))
        self.assertFalse(self.option("wrap"))

    def test_new_split_option_repair_preserves_distinct_global_defaults(self):
        self.editor.command("setglobal wrap")
        self.editor.command("setlocal nowrap")
        self.render(["First sentence. Second sentence. Last sentence."], width=80)
        self.editor.command("vsplit")
        self.settle()
        self.assertTrue(self.editor.api.get_option_value("wrap", {"scope": "global"}))
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertFalse(self.option("wrap"))
        self.editor.command("close")
        self.assertFalse(self.option("wrap"))
        self.assertTrue(self.editor.api.get_option_value("wrap", {"scope": "global"}))

    def test_own_marks_do_not_affect_hard_formatting(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        before = self.editor.exec_lua(
            "return require('mdwrap').format_lines(vim.api.nvim_buf_get_lines(0, 0, -1, false), {bufnr = vim.api.nvim_get_current_buf(), width = 32})"
        )
        self.editor.exec_lua("""
            local opts = require('mdwrap.integrations.render_markdown').extend({})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        after = self.editor.exec_lua(
            "return require('mdwrap').format_lines(vim.api.nvim_buf_get_lines(0, 0, -1, false), {bufnr = vim.api.nvim_get_current_buf(), width = 32})"
        )
        self.assertEqual(before, after)

    def test_unsupported_lines_use_native_wrap(self):
        for source in (
            "First.\tSecond. Third. Fourth.",
            "x" * 80,
            "`" + "x" * 80 + "`",
            "First. [Link](https://example.test/a/very/long/path). Last.",
        ):
            self.render([source], width=24)
            self.assertFalse(self.marks())
            self.assertTrue(self.option("wrap"))

    def test_cross_line_conceal_and_repeated_inline_marks_fall_back(self):
        self.render(
            ["prefix", "First sentence. Second sentence. Last sentence.", "suffix"],
            width=30,
        )
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_create_namespace('display-test')
            vim.api.nvim_buf_set_extmark(0, namespace, 0, 0, {end_row = 2, end_col = 1, conceal = ''})
            require('mdwrap.display').refresh()
        """)
        self.assertFalse(self.marks())
        self.editor.exec_lua("""
            local namespace = vim.api.nvim_get_namespaces()['display-test']
            vim.api.nvim_buf_clear_namespace(0, namespace, 0, -1)
            vim.api.nvim_buf_set_extmark(0, namespace, 1, 0, {
                virt_text = {{'icon '}}, virt_text_pos = 'inline', virt_text_repeat_linebreak = true,
            })
            require('mdwrap.display').refresh()
        """)
        self.assertFalse(self.marks())

    def test_callback_composition_without_renderer_dependency(self):
        result = self.editor.exec_lua("""
            local count = 0
            local original = {on = {render = function() count = count + 1 end}, heading = {enabled = false}}
            local adapter = require('mdwrap.integrations.render_markdown')
            local extended = adapter.extend(original)
            extended.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
            return {count, original.on.render ~= extended.on.render, not extended.heading.enabled,
                adapter.extend(extended) == extended, package.loaded['render-markdown'] == nil}
        """)
        self.assertEqual(result, [1, True, True, True, True])

    def test_missing_api_is_safe(self):
        result = self.editor.exec_lua("""
            vim.api.nvim__ns_set = nil
            local opts = require('mdwrap.integrations.render_markdown').extend({heading = {enabled = false}})
            return {opts.on == nil, not opts.heading.enabled, #_G.display_messages}
        """)
        self.assertEqual(result, [True, True, 1])
        self.assertFalse(self.option("wrap"))

    def test_internal_failure_restores_options(self):
        self.source(["First sentence. Second sentence. Last sentence."])
        self.editor.exec_lua("""
            require('mdwrap.blocks').split = function() error('test parser failure') end
            local opts = require('mdwrap.integrations.render_markdown').extend({})
            opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
        """)
        self.settle()
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.assertEqual(len(self.editor.exec_lua("return _G.display_messages")), 1)

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_visual_modes_preserve_all_paragraph_breaks(self):
        self.setup_renderer({"max_width": 20, "wrap_sentence": True})
        line = "First sentence. [Link](https://x). Last sentence."
        self.source([line, "", line, "", line])
        self.settle()
        before = self.snapshot()
        columns = [(mark[1], mark[2]) for mark in self.marks()]
        self.assertEqual({row for row, _ in columns}, {0, 2, 4})
        for key in ("v", "V", "\x16"):
            with self.subTest(mode=key):
                self.editor.input(key)
                self.settle()
                self.assertTrue(self.option("wrap"))
                self.assertEqual([(mark[1], mark[2]) for mark in self.marks()], columns)
                self.assertIn("https", "".join(self.rows(3)))
                self.editor.input("jj")
                self.settle()
                self.assertEqual([(mark[1], mark[2]) for mark in self.marks()], columns)
                self.assertIn("https", "".join(self.rows(7)[4:7]))
                self.assertNotIn("https", "".join(self.rows(11)[8:11]))
                self.assertEqual(before, self.snapshot())
                self.editor.input("\x1bgg0")
                self.settle()
                self.assertNotIn("https", "".join(self.rows(11)))
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_can_still_disable_rendering_in_visual(self):
        self.setup_renderer({"max_width": 24}, {"render_modes": ["n"]})
        line = "First sentence. Second sentence. Last sentence."
        self.source([line, "", line])
        self.settle()
        for key in ("v", "V", "\x16"):
            with self.subTest(mode=key):
                self.assertTrue(self.marks())
                self.editor.input(key)
                self.settle()
                self.assertFalse(self.marks())
                self.assertFalse(self.option("wrap"))
                self.editor.input("\x1b")
                self.settle()
                self.assertTrue(self.marks())

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_insert_native_keeps_other_rows_wrapped(self):
        self.setup_renderer({"max_width": 24})
        line = "First sentence. [Link](https://x). Last sentence."
        self.source([line, "", line])
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
        self.editor.input("iX")
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {2})
        self.assertTrue(self.option("wrap"))
        self.assertEqual(self.editor.current.buffer[:], ["X" + line, "", line])
        self.editor.input("\x1b")
        self.settle()
        self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_insert_wrap_tracks_anti_conceal_without_releasing_options(
        self,
    ):
        self.setup_renderer(
            {"insert_mode": "wrap", "max_width": 20, "wrap_sentence": True}
        )
        line = "First sentence. [Link](https://x). Last sentence."
        self.source([line])
        self.settle()
        self.assertNotIn("https", "".join(self.rows(6)))
        rendered = self.marks()
        self.editor.exec_lua("""
            _G.wrap_restores = 0
            local setter = vim.api.nvim_set_option_value
            vim.api.nvim_set_option_value = function(name, value, opts)
                if name == 'wrap' and value == false then _G.wrap_restores = _G.wrap_restores + 1 end
                return setter(name, value, opts)
            end
        """)
        self.editor.input("i")
        self.settle()
        self.assertIn("https", "".join(self.rows(6)))
        self.assertEqual(
            [mark[2] for mark in self.marks()], [mark[2] for mark in rendered]
        )
        self.assertNotEqual(
            [mark[3]["virt_text"] for mark in self.marks()],
            [mark[3]["virt_text"] for mark in rendered],
        )
        self.assertEqual(
            self.rows(3), ["First sentence.", "[Link](https://x). Last", "sentence."]
        )
        for text in ("X", "Y", "Z"):
            self.editor.input(text)
            self.settle()
            self.assertTrue(self.marks())
            self.assertTrue(self.option("wrap"))
        self.assertEqual(self.editor.current.buffer[:], ["XYZ" + line])
        self.assertEqual(self.editor.exec_lua("return _G.wrap_restores"), 0)
        self.editor.input("\x1b")
        self.settle()
        self.assertNotIn("https", "".join(self.rows(6)))
        self.assertEqual(self.editor.exec_lua("return _G.display_messages"), [])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_can_still_disable_rendering_in_insert(self):
        self.setup_renderer({"insert_mode": "wrap"}, {"render_modes": ["n"]})
        self.source(["First sentence. Second sentence. Last sentence."])
        self.settle()
        self.assertTrue(self.marks())
        self.editor.input("i")
        self.settle()
        self.assertFalse(self.marks())
        self.assertFalse(self.option("wrap"))
        self.editor.input("\x1b")
        self.settle()
        self.assertTrue(self.marks())

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_concealed_link_preserves_line_start_punctuation(
        self,
    ) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        prefix = "我需要将 改写成一篇学术论文，准备投稿至亚太经济，下面是它的"
        continuation = "另外，你也用 schola 找一些期刊的学术论文了解它的体例。"
        link = "[投稿须知](https://ytjj.cbpt.cnki.net/EditorGN/PromptPageInfo.aspx?t=v&c=1)"
        for separator in (", ", "，"):
            with self.subTest(separator=separator):
                self.source([prefix + link + separator + continuation])
                self.settle()
                before = self.snapshot()
                for width in (100, 120):
                    with self.subTest(width=width):
                        self.editor.ui_try_resize(width, 16)
                        self.settle()
                        expected = [
                            prefix + "\U000f059f 投稿须知" + separator.strip(),
                            continuation,
                        ]
                        if self.conceal_aware_wrap():
                            expected = [
                                prefix + "\U000f059f 投稿须知" + separator + "另外，你",
                                "也用 schola 找一些期刊的学术论文了解它的体例。",
                            ]
                        self.assertEqual(self.rows(2), expected)
                        if not self.conceal_aware_wrap():
                            self.assertTrue(self.marks())
                        self.assert_no_legacy_link_marks()
                        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_concealed_link_punctuation_preserves_following_text_on_resize(
        self,
    ) -> None:
        self.setup_renderer({"max_width": 32, "wrap_sentence": True})
        for separator in ("，", ", "):
            with self.subTest(separator=separator):
                self.source(
                    ["正文正文正文[文档](https://example.com)" + separator + "后文"]
                )
                self.settle()
                before = self.snapshot()
                for width in (40, 41, 43, 45, 50, 32, 45):
                    with self.subTest(width=width):
                        self.editor.ui_try_resize(width, 16)
                        self.settle()
                        visible = "".join(row for row in self.rows(6) if row != "~")
                        self.assertEqual(
                            visible.replace(" ", ""),
                            "正文正文正文\U000f059f文档" + separator.strip() + "后文",
                        )
                        if width == 45:
                            if self.conceal_aware_wrap():
                                self.assertEqual(
                                    self.rows(1),
                                    [
                                        "正文正文正文\U000f059f 文档"
                                        + separator
                                        + "后文"
                                    ],
                                )
                            else:
                                self.assertEqual(
                                    self.rows(2),
                                    [
                                        "正文正文正文\U000f059f 文档"
                                        + separator
                                        + "后",
                                        "文",
                                    ],
                                )
                        self.assert_no_legacy_link_marks()
                        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_concealed_link_uses_native_wrap_when_safe(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        prefix = "我需要将 改写成一篇学术论文，准备投稿至亚太经济，下面是它的"
        suffix = "另外，你也用 schola 找一些期刊的学术论文了解它的体例。"
        link = "[投稿须知](https://ytjj.cbpt.cnki.net/EditorGN/PromptPageInfo.aspx?t=v&c=1)"
        self.source([prefix + link + suffix])
        self.settle()
        before = self.snapshot()
        for width in (100, 120):
            with self.subTest(width=width):
                self.editor.ui_try_resize(width, 16)
                self.settle()
                expected = [prefix + "\U000f059f 投稿须知", suffix]
                if self.conceal_aware_wrap():
                    expected = [
                        prefix + "\U000f059f 投稿须知另外，你也",
                        "用 schola 找一些期刊的学术论文了解它的体例。",
                    ]
                self.assertEqual(self.rows(2), expected)
                if not self.conceal_aware_wrap():
                    self.assertEqual(self.marks(), [])
                self.assert_no_legacy_link_marks()
                self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_link_moves_whole_punctuation_run(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        link = "[说明](https://example.com/" + "x" * 45 + ")"
        source = "甲" * 15 + link + "」。后文"
        self.editor.ui_try_resize(80, 16)
        self.source([source])
        self.settle()
        expected = [
            "甲" * 15 + "\U000f059f 说明」。",
            "后文",
        ]
        if self.conceal_aware_wrap():
            expected = ["甲" * 15 + "\U000f059f 说明」。后文"]
        self.assertEqual(self.rows(len(expected)), expected)
        self.assert_no_legacy_link_marks()
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_link_after_punctuation_keeps_visual_break(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        prefix = "我需要将 改写成一篇学术论文，准备投稿至亚太经济，下面是它的，"
        continuation = "另外，你也用 schola 找一些期刊的学术论文了解它的体例。"
        link = "[投稿须知](https://ytjj.cbpt.cnki.net/EditorGN/PromptPageInfo.aspx?t=v&c=1)"
        source = prefix + link + "，" + continuation
        self.editor.ui_try_resize(100, 16)
        self.source([source])
        self.settle()
        expected = [
            prefix + "\U000f059f 投稿须知，",
            continuation,
        ]
        if self.conceal_aware_wrap():
            expected = [
                prefix + "\U000f059f 投稿须知，另外，",
                "你也用 schola 找一些期刊的学术论文了解它的体例。",
            ]
        self.assertEqual(self.rows(2), expected)
        self.assert_no_legacy_link_marks()
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_links_on_one_row_each_move_punctuation(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        link = "[说明](https://example.com/" + "x" * 45 + ")"
        source = "甲" * 15 + link + "，" + "乙" * 5 + link + "，后文"
        self.editor.ui_try_resize(80, 16)
        self.source([source])
        self.settle()
        expected = [
            "甲" * 15 + "\U000f059f 说明，",
            "乙" * 5 + "\U000f059f 说明，",
            "后文",
        ]
        if self.conceal_aware_wrap():
            expected = [
                "甲" * 15 + "\U000f059f 说明，" + "乙" * 5 + "\U000f059f 说明，后文",
            ]
        self.assertEqual(self.rows(len(expected)), expected)
        marks = self.marks()
        if not self.conceal_aware_wrap():
            self.assertEqual(sum(mark[3].get("conceal") == "" for mark in marks), 2)
            self.assertEqual(sum("virt_text" in mark[3] for mark in marks), 2)
        self.assert_no_legacy_link_marks()
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_later_link_punctuation_preserves_text_on_the_same_native_row(self) -> None:
        self.setup_renderer({"max_width": 60, "wrap_sentence": True})
        link = "[说明](https://example.com/" + "x" * 27 + ")"
        source = "甲" * 15 + link + "，" + "乙" * 5 + link + "，后文"
        self.editor.ui_try_resize(80, 16)
        self.source([source])
        self.settle()
        visible = "".join(row for row in self.rows(6) if row != "~")
        self.assertEqual(
            visible.replace(" ", ""),
            "甲" * 15 + "\U000f059f说明，" + "乙" * 5 + "\U000f059f说明，后文",
        )
        self.assert_no_legacy_link_marks()
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_autolink_and_wiki_link_move_punctuation(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        cases = [
            (
                100,
                "甲" * 8 + "<https://example.com/" + "x" * 40 + ">，后文",
                [
                    "甲" * 8 + "\U000f059f https://example.com/" + "x" * 40 + "，",
                    "后文",
                ],
            ),
            (
                100,
                "甲" * 10 + "[[" + "x" * 30 + "|显示]]，后文",
                ["甲" * 10 + "\U000f15d6 显示，后文"],
            ),
        ]
        for width, source, expected in cases:
            with self.subTest(width=width):
                self.editor.ui_try_resize(width, 16)
                self.source([source])
                self.settle()
                self.assertEqual(self.rows(len(expected)), expected)
                self.assert_no_legacy_link_marks()
                self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_unrepresentable_link_label_delimiter_text_is_not_an_endpoint(self) -> None:
        self.setup_renderer({"max_width": 80, "wrap_sentence": True})
        link = "[a `](` b](https://example.com/" + "x" * 30 + ")"
        source = "甲" * 10 + link + "，后文"
        self.editor.ui_try_resize(80, 16)
        self.source([source])
        self.settle()
        expected = [
            "甲" * 10 + "\U000f059f a ]( b，",
            "后文",
        ]
        if self.conceal_aware_wrap():
            expected = ["甲" * 10 + "\U000f059f a ]( b，后文"]
        self.assertEqual(self.rows(len(expected)), expected)
        self.assert_no_legacy_link_marks()
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_hard_wrapping_concealed_link_uses_label_and_renderer_icon(self):
        self.setup_renderer()
        for url in ("https://example.com/x", "https://example.com/" + "x" * 160):
            with self.subTest(url=url):
                link = f"[文档]({url})"
                source = ["甲甲" + link + "乙乙丙丙丁丁。"]
                expected = ["甲甲" + link + "乙", "乙丙丙丁丁。"]
                self.source(source)
                self.settle()
                # 12 columns: 甲甲 (4) + renderer icon (2) + 文档 (4) + 乙 (2).
                # Both entry points must ignore the hidden URL, preserve its bytes,
                # and include the renderer's extra width even for a very long URL.
                output = self.editor.exec_lua("""
                    return require('mdwrap').format_lines(vim.api.nvim_buf_get_lines(0, 0, -1, false), {
                        bufnr = vim.api.nvim_get_current_buf(), width = 12, wrap_sentence = true,
                    })
                """)
                self.assertEqual(output, expected)
                self.assertEqual(self.editor.current.buffer[:], source)
                self.editor.exec_lua(
                    "require('mdwrap').format_buffer(0, {width = 12, wrap_sentence = true})"
                )
                self.assertEqual(self.editor.current.buffer[:], expected)
                self.settle()
                self.editor.exec_lua(
                    "require('mdwrap').format_buffer(0, {width = 12, wrap_sentence = true})"
                )
                self.assertEqual(self.editor.current.buffer[:], expected)

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_footnote_combines_conceal_and_inline_virt_text(self):
        self.setup_renderer(
            {"max_width": 24, "wrap_sentence": True},
            {
                "link": {
                    "footnote": {
                        "icon": "",
                        "prefix": "[",
                        "suffix": "]",
                        "superscript": False,
                    }
                }
            },
        )
        source = "Footnote wrapping stays aligned[^1] after concealed markup and inline text."
        self.source([source])
        self.settle()
        self.assertEqual(
            self.rows(4),
            [
                "Footnote wrapping stays",
                "aligned[1] after",
                "concealed markup and",
                "inline text.",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_footnote_definition_uses_stable_substring_widths(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 window-independent substring width regression")
        self.setup_renderer()
        source = "[^hnipo-statistics]: 数据来自 H-NIPO 数据库 [@sevenett2025industrial]，按公告年统计并按政策编号去重。2020–2023 年全球年均新增产业政策 3,650 项，2010–2019 年年均 1,730 项，倍数为 3650÷1730≈2.11；2020–2023 年新增政策共 14,598 项，其中贸易扭曲性措施（Red、Amber 类）12,117 项，占比为 12117÷14598≈83.00%。"
        self.editor.ui_try_resize(100, 16)
        self.source([source])
        self.settle()
        self.assertEqual(
            self.rows(4),
            [
                "\U000f0bd4 ʰⁿⁱᵖᵒ⁻ˢᵗᵃᵗⁱˢᵗⁱᶜˢ: 数据来自 H-NIPO 数据库 @sevenett2025industrial，按公告年统计并按政策编号去重。",
                "2020–2023 年全球年均新增产业政策 3,650 项，2010–2019 年年均 1,730 项，倍数为 3650÷1730≈2.11；",
                "2020–2023 年新增政策共 14,598 项，其中贸易扭曲性措施（Red、Amber 类）12,117 项，",
                "占比为 12117÷14598≈83.00%。",
            ],
        )
        self.assertEqual(self.editor.current.buffer[:], [source])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_render_markdown(self):
        self.editor.exec_lua("vim.opt.runtimepath:append(...)", str(RENDER))
        self.editor.exec_lua("""
            local opts = require('mdwrap.integrations.render_markdown').extend({
                debounce = 0, anti_conceal = {enabled = false},
                win_options = {concealcursor = {rendered = 'n'}},
                heading = {enabled = false}, code = {enabled = false},
            })
            require('render-markdown').setup(opts)
            vim.cmd('runtime! plugin/render-markdown.lua')
        """)
        self.source(["First sentence. [Link](https://x). Last sentence."])
        self.settle()
        if not self.conceal_aware_wrap():
            self.assertTrue(self.marks())
        self.assert_no_legacy_link_marks()
        visible = "\n".join(self.rows(3))
        self.assertNotIn("https", visible)
        self.assertIn("Last sentence.", visible)
        self.assertNotIn("[", visible)
        self.editor.ui_try_resize(24, 16)
        self.settle()
        expected = ["First sentence.", "\U000f059f Link.", "Last sentence."]
        if self.conceal_aware_wrap():
            expected = ["First sentence. \U000f059f Link.", "Last sentence."]
        self.assertEqual(self.rows(len(expected)), expected)
        self.assert_no_legacy_link_marks()
        self.editor.exec_lua("require('render-markdown').disable()")
        self.settle()
        self.assertFalse(self.marks())

    def test_bottom_clipped_paragraph_wraps_immediately_without_oscillation(self):
        self.editor.ui_try_resize(80, 10)
        self.editor.exec_lua("""
            vim.o.display = 'lastline'
            vim.o.smoothscroll = true
        """)
        paragraph = (
            "这是一段测试视口底部截断行为的中文长段落，用来确认即使段落末尾仍在窗口底边之外，"
            "屏幕上已经露出的前几行也必须立即按最大宽度折行，绝不能在逐行滚动时来回跳变。"
            "这里继续补足第三句话的长度，保证即便在八十列全宽未折行状态下该段也至少占据三行屏幕行从而跨过底边。"
        )
        self.render(
            [paragraph, "", paragraph, "", paragraph, "", paragraph],
            width=80,
            display_options={"wrap_sentence": True, "max_width": 48, "right_margin": 0},
        )
        visible = self.rows(15)
        for index, text in enumerate(visible):
            width = self.editor.api.strwidth(text.rstrip("@ "))
            self.assertLessEqual(
                width, 48, f"row {index + 1} exceeded max_width while clipped: {text!r}"
            )
        for _ in range(5):
            self.editor.exec_lua(
                'vim.api.nvim_feedkeys(vim.keycode("<C-e>"), "nx", false); vim.cmd("redraw!")'
            )
            sync_rows = self.rows(15)
            self.settle()
            settled_rows = self.rows(15)
            self.assertEqual(sync_rows, settled_rows)
            for text in settled_rows:
                self.assertLessEqual(self.editor.api.strwidth(text.rstrip("@< ")), 48)

    def test_scroll_synchronously_renders_incoming_paragraphs_on_first_frame(self):
        paragraphs = []
        for idx in range(1, 26):
            paragraphs.append(
                f"第 {idx:02d} 段中文长文本包含 **加粗** 与 `code`，用于在宽窗口下验证翻页与回滚的首帧同步折行效果，避免先铺满全宽再在下一拍塌缩重排。"
            )
            paragraphs.append("")
        self.editor.exec_lua("vim.o.display = 'lastline'")
        self.render(
            paragraphs,
            width=90,
            display_options={"wrap_sentence": True, "max_width": 52, "right_margin": 0},
        )
        for keys in ["<C-d>", "<C-d>", "G", "<C-u>", "gg"]:
            frames = self.editor.exec_lua(
                """
                local keys = ...
                local function grab()
                    local out = {}
                    for r = 1, 15 do
                        local c = {}
                        for col = 1, 90 do c[#c + 1] = vim.fn.screenstring(r, col) end
                        out[#out + 1] = (table.concat(c):gsub(' +$', ''))
                    end
                    return out
                end
                vim.api.nvim_feedkeys(vim.keycode(keys), 'nx', false)
                vim.cmd('redraw!')
                local first = grab()
                vim.wait(40, function() return false end, 5)
                vim.cmd('redraw!')
                local second = grab()
                return { first = first, second = second }
            """,
                keys,
            )
            self.assertEqual(
                frames["first"],
                frames["second"],
                f"second-frame reflow detected after {keys}",
            )
            for line in frames["first"]:
                self.assertLessEqual(self.editor.api.strwidth(line.rstrip("@ ")), 52)

    def test_scroll_retains_row_plan_cache_across_viewport_roundtrip(self):
        paragraphs = [
            f"第 {idx:02d} 段用于验证跨视口往返滚动不会重复执行断行规划的中文测试段落文本。"
            for idx in range(1, 40)
        ]
        self.render(
            paragraphs,
            width=40,
            display_options={"wrap_sentence": True, "right_margin": 0},
        )
        self.editor.exec_lua("""
            local layout = require('mdwrap.layout')
            local orig = layout.plan
            _G.plan_calls = 0
            layout.plan = function(...)
                _G.plan_calls = _G.plan_calls + 1
                return orig(...)
            end
        """)
        self.editor.command("normal! G")
        self.settle()
        down_calls = self.editor.exec_lua("return _G.plan_calls")
        self.assertGreater(down_calls, 0)
        self.editor.exec_lua("_G.plan_calls = 0")
        self.editor.command("normal! gg")
        self.settle()
        self.editor.command("normal! G")
        self.settle()
        self.assertEqual(self.editor.exec_lua("return _G.plan_calls"), 0)

    def test_smooth_scroll_manages_and_restores_window_options_and_validates_config(self):
        self.editor.exec_lua("vim.o.scrolloff = 3; vim.o.smoothscroll = false")
        self.render(
            ["First sentence. Second sentence. Last sentence."],
            width=34,
            display_options={"max_width": 30},
        )
        with self.assertRaises(pynvim.NvimError):
            self.editor.exec_lua(
                "require('mdwrap.display').configure({max_width = 20, smooth_scroll = 'bad'})"
            )
        with self.assertRaises(pynvim.NvimError):
            self.editor.exec_lua(
                "require('mdwrap.display').configure({max_width = 20, smooth_scroll = {keys = {'x'}}})"
            )
        if self.conceal_aware_wrap():
            self.assertTrue(self.option("smoothscroll"))
            self.assertEqual(
                self.editor.api.get_option_value("scrolloff", {"scope": "global"}), 3
            )
            self.assertEqual(
                self.editor.api.get_option_value(
                    "scrolloff", {"scope": "local", "win": 0}
                ),
                0,
            )
            self.editor.exec_lua(
                "require('mdwrap.display').configure({max_width = 30, smooth_scroll = {keys = false}})"
            )
            self.settle()
            self.assertTrue(self.option("smoothscroll"))
            self.assertEqual(
                self.editor.api.get_option_value(
                    "scrolloff", {"scope": "local", "win": 0}
                ),
                -1,
            )
            self.editor.exec_lua(
                "require('mdwrap.display').configure({max_width = 30, smooth_scroll = true})"
            )
            self.settle()
            self.assertEqual(
                self.editor.api.get_option_value(
                    "scrolloff", {"scope": "local", "win": 0}
                ),
                0,
            )
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        self.assertFalse(self.option("smoothscroll"))
        self.assertEqual(
            self.editor.api.get_option_value("scrolloff", {"scope": "local", "win": 0}),
            -1,
        )
        self.assertEqual(
            self.editor.api.get_option_value("scrolloff", {"scope": "global"}), 3
        )

    def test_smooth_scroll_screen_line_jk_and_visual_mode_prevent_paragraph_jumps(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 screen-line smooth_scroll test")
        self.editor.exec_lua("""
            vim.o.scrolloff = 3
            vim.o.display = 'lastline'
            vim.keymap.set({'n', 'v'}, 'j', 'gj')
            vim.keymap.set({'n', 'v'}, 'k', 'gk')
        """)
        paragraphs = []
        for idx in range(1, 9):
            sentences = "".join(
                f"第{idx}段第{k}句包含**概念**与[文献](https://example.com/paper/{idx}/{k})的说明。"
                for k in range(1, 7)
            )
            paragraphs.append(sentences)
            paragraphs.append("")
        self.render(
            paragraphs,
            width=76,
            display_options={"wrap_sentence": True, "max_width": 56, "right_margin": 0},
        )
        trace = self.editor.exec_lua("""
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            local down_rows, up_rows = {}, {}
            local function srow()
                local c = vim.api.nvim_win_get_cursor(0)
                return vim.fn.screenpos(0, c[1], c[2] + 1).row
            end
            down_rows[#down_rows + 1] = srow()
            for _ = 1, 18 do
                vim.api.nvim_feedkeys('j', 'mx', false)
                vim.cmd('redraw!')
                down_rows[#down_rows + 1] = srow()
            end
            local skip_seen_up = false
            up_rows[#up_rows + 1] = srow()
            for _ = 1, 12 do
                vim.api.nvim_feedkeys('k', 'mx', false)
                vim.cmd('redraw!')
                up_rows[#up_rows + 1] = srow()
                if vim.fn.winsaveview().skipcol > 0 then skip_seen_up = true end
            end
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            vim.api.nvim_feedkeys('3j', 'mx', false)
            vim.cmd('redraw!')
            local after_3j = { cur = vim.api.nvim_win_get_cursor(0), row = srow() }
            vim.api.nvim_feedkeys('v8j', 'mx', false)
            vim.cmd('redraw!')
            local after_visual = {
                mode = vim.fn.mode(),
                anchor = vim.fn.getpos('v')[2],
                row = srow(),
                skipcol = vim.fn.winsaveview().skipcol,
            }
            vim.api.nvim_feedkeys(vim.keycode('<Esc>'), 'nx', false)
            return {
                down_rows = down_rows,
                up_rows = up_rows,
                skip_seen_up = skip_seen_up,
                after_3j = after_3j,
                after_visual = after_visual,
            }
        """)
        # Upward k must strictly move/pin by at most 1 row per step and use skipcol > 0
        self.assertTrue(trace["skip_seen_up"])
        for prev, curr in zip(trace["up_rows"], trace["up_rows"][1:]):
            self.assertLessEqual(
                abs(curr - prev), 1, f"upward k jumped screen rows: {trace['up_rows']}"
            )
        # Downward j must never suffer the old 4-8 row whole-paragraph jump
        for prev, curr in zip(trace["down_rows"], trace["down_rows"][1:]):
            self.assertLessEqual(
                abs(curr - prev),
                2,
                f"downward j jumped whole paragraph: {trace['down_rows']}",
            )
        self.assertEqual(trace["after_3j"]["cur"][0], 1)
        self.assertEqual(trace["after_3j"]["row"], 4)
        self.assertEqual(trace["after_visual"]["mode"], "v")
        self.assertEqual(trace["after_visual"]["anchor"], 1)
        self.assertGreater(trace["after_visual"]["skipcol"], 0)
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        buf_maps = self.editor.exec_lua(
            "return vim.fn.maparg('j', 'n', false, true).buffer or 0"
        )
        self.assertEqual(buf_maps, 0)

    def test_same_text_replacement_and_buffer_reload_rebuild_padding_marks(self):
        import tempfile

        text = "First sentence. Second sentence. Last sentence."
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
            handle.write(text + "\n")
            temp_path = handle.name
        try:
            self.editor.ui_try_resize(40, 12)
            self.editor.exec_lua(
                """
                local path = ...
                vim.cmd('edit ' .. vim.fn.fnameescape(path))
                vim.bo.filetype = 'markdown'
                vim.treesitter.start(0, 'markdown')
                _G.render_opts = require('mdwrap.integrations.render_markdown').extend({}, {right_margin = 0})
                _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
            """,
                temp_path,
            )
            self.settle()
            expected_rows = ["First sentence. Second sentence.", "Last sentence."]
            self.assertEqual(self.rows(2), expected_rows)
            initial_cols = [mark[2] for mark in self.marks()]
            self.assertEqual(initial_cols, [33])

            # Same-text replacement shifts existing right_gravity=false marks to col 0 unless rebuilt
            self.editor.exec_lua("""
                local line = vim.api.nvim_buf_get_lines(0, 0, 1, false)[1]
                vim.api.nvim_buf_set_lines(0, 0, 1, false, {line})
            """)
            self.settle()
            self.assertEqual([mark[2] for mark in self.marks()], [33])
            self.assertEqual(self.rows(2), expected_rows)

            # Buffer reload (:edit!) must rebuild padding marks at exact break columns
            self.editor.exec_lua("""
                vim.cmd('edit!')
                vim.bo.filetype = 'markdown'
                vim.treesitter.start(0, 'markdown')
                _G.render_opts.on.render({buf = vim.api.nvim_get_current_buf(), win = vim.api.nvim_get_current_win()})
            """)
            self.settle()
            self.assertEqual([mark[2] for mark in self.marks()], [33])
            self.assertEqual(self.rows(2), expected_rows)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_smooth_scroll_preserves_compound_and_imperative_motion_mappings(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 smooth_scroll mapping preservation test")
        self.editor.exec_lua("""
            _G.custom_k_calls = 0
            vim.keymap.set('n', 'gj', 'gj<Cmd>let g:gj_extra = 1<CR>', {noremap = true})
            vim.keymap.set('n', 'j', 'gj<Cmd>let g:j_extra = 1<CR>', {noremap = true})
            vim.keymap.set('n', 'k', function()
                _G.custom_k_calls = _G.custom_k_calls + 1
                vim.cmd('normal! gk')
            end)
        """)
        paragraph = "这是一段用于确认带附加动作的自定义移动映射不会被显示层静默吞掉尾随命令的测试文本。"
        self.render(
            [paragraph, "", paragraph],
            width=40,
            display_options={"wrap_sentence": True, "right_margin": 0},
        )
        result = self.editor.exec_lua("""
            vim.cmd('normal! gg0')
            vim.api.nvim_feedkeys('j', 'mx', false)
            vim.api.nvim_feedkeys('gj', 'mx', false)
            vim.api.nvim_feedkeys('k', 'mx', false)
            return {
                j_extra = vim.g.j_extra or 0,
                gj_extra = vim.g.gj_extra or 0,
                k_calls = _G.custom_k_calls,
                j_buf = vim.fn.maparg('j', 'n', false, true).buffer or 0,
                gj_buf = vim.fn.maparg('gj', 'n', false, true).buffer or 0,
                k_buf = vim.fn.maparg('k', 'n', false, true).buffer or 0,
            }
        """)
        self.assertEqual(result["j_extra"], 1)
        self.assertEqual(result["gj_extra"], 1)
        self.assertEqual(result["k_calls"], 1)
        self.assertEqual(result["j_buf"], 0)
        self.assertEqual(result["gj_buf"], 0)
        self.assertEqual(result["k_buf"], 0)

    def test_smooth_scroll_accounts_for_winbar_and_floating_window_borders(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 smooth_scroll winbar/float geometry test")
        self.editor.exec_lua("""
            vim.o.scrolloff = 2
            vim.o.display = 'lastline'
            vim.keymap.set({'n', 'x'}, 'j', 'gj')
            vim.keymap.set({'n', 'x'}, 'k', 'gk')
        """)
        paragraph = (
            "这是一句用来测试浮窗顶部边框与标题栏坐标偏移的长段落中文句子。" * 14
        )
        self.render(
            [paragraph, "", paragraph],
            width=50,
            display_options={"wrap_sentence": True, "max_width": 40, "right_margin": 0},
        )
        # 1) Normal window with winbar: upward 'k' at winline == 4 -> 3 (1 + scrolloff) must trigger <C-y>!
        winbar_up = self.editor.exec_lua("""
            vim.wo[0].winbar = 'Title Bar'
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            local text_h = vim.fn.getwininfo(vim.api.nvim_get_current_win())[1].height
            for _ = 1, text_h + 4 do
                vim.api.nvim_feedkeys('j', 'mx', false)
                vim.cmd('redraw!')
            end
            -- Step upward until winline == 4 (1 row below top scrolloff margin 1 + 2 = 3)
            while vim.fn.winline() > 4 do
                vim.api.nvim_feedkeys('k', 'mx', false)
                vim.cmd('redraw!')
            end
            -- Moving from winline 4 -> 3 hits 1 + scrolloff (3) WITHOUT scrolling yet;
            -- next k from 3 -> 2 MUST scroll up 1 row via <C-y> keeping winline == 3!
            local before_hit = vim.fn.winsaveview()
            vim.api.nvim_feedkeys('k', 'mx', false)
            vim.cmd('redraw!')
            local at_top_margin = { view = vim.fn.winsaveview(), wl = vim.fn.winline() }
            vim.api.nvim_feedkeys('k', 'mx', false)
            vim.cmd('redraw!')
            local after_top_margin = { view = vim.fn.winsaveview(), wl = vim.fn.winline() }
            vim.wo[0].winbar = ''
            return { before_hit = before_hit, at_top_margin = at_top_margin, after_top_margin = after_top_margin }
        """)
        self.assertEqual(
            winbar_up["at_top_margin"]["view"]["skipcol"],
            winbar_up["before_hit"]["skipcol"],
        )
        self.assertEqual(winbar_up["at_top_margin"]["wl"], 3)
        self.assertEqual(winbar_up["after_top_margin"]["wl"], 3)
        self.assertLess(
            winbar_up["after_top_margin"]["view"]["skipcol"],
            winbar_up["at_top_margin"]["view"]["skipcol"],
        )

        # 2) Floating window with top border: text_h = 8, scrolloff = 2 -> 5 presses reach winline 6 with skipcol == 0!
        float_trace = self.editor.exec_lua("""
            local buf = vim.api.nvim_get_current_buf()
            local fwin = vim.api.nvim_open_win(buf, true, {
                relative = 'editor', row = 1, col = 2, width = 40, height = 8, border = 'single',
            })
            require('mdwrap.display').refresh()
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            for _ = 1, 5 do
                vim.api.nvim_feedkeys('j', 'mx', false)
                vim.cmd('redraw!')
            end
            local at_boundary = { view = vim.fn.winsaveview(), wl = vim.fn.winline() }
            vim.api.nvim_feedkeys('j', 'mx', false)
            vim.cmd('redraw!')
            local after_boundary = { view = vim.fn.winsaveview(), wl = vim.fn.winline() }
            vim.api.nvim_win_close(fwin, true)
            return { at_boundary = at_boundary, after_boundary = after_boundary }
        """)
        self.assertEqual(float_trace["at_boundary"]["view"]["topline"], 1)
        self.assertEqual(float_trace["at_boundary"]["view"]["skipcol"], 0)
        self.assertEqual(float_trace["at_boundary"]["wl"], 6)
        self.assertGreater(float_trace["after_boundary"]["view"]["skipcol"], 0)
        self.assertEqual(float_trace["after_boundary"]["wl"], 6)

    def test_user_buffer_local_keymap_changes_survive_display_cleanup(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 buffer-local keymap preservation test")
        self.editor.exec_lua("vim.keymap.set('n', 'j', 'gj')")
        self.render(
            ["First sentence. Second sentence. Last sentence."],
            width=34,
        )
        self.assertEqual(
            self.editor.exec_lua("return vim.fn.maparg('j', 'n', false, true).buffer"),
            1,
        )
        # User replaces buffer-local 'j' and 'gj' while display is active
        self.editor.exec_lua("""
            vim.keymap.set('n', 'j', 'gjzz', { buffer = 0 })
            vim.keymap.set('n', 'gj', 'gj<Cmd>let g:kept_user_gj = 1<CR>', { buffer = 0 })
        """)
        self.editor.exec_lua("require('mdwrap.display').refresh()")
        self.editor.command("MdwrapDisplay disable")
        self.settle()
        preserved = self.editor.exec_lua("""
            return {
                j = vim.fn.maparg('j', 'n', false, true),
                gj = vim.fn.maparg('gj', 'n', false, true),
            }
        """)
        self.assertEqual(preserved["j"].get("buffer"), 1)
        self.assertEqual(preserved["j"].get("rhs"), "gjzz")
        self.assertEqual(preserved["gj"].get("buffer"), 1)
        self.assertEqual(
            preserved["gj"].get("rhs"), "gj<Cmd>let g:kept_user_gj = 1<CR>"
        )

    def test_smooth_scroll_lua_expr_callback_support(self):
        if not self.conceal_aware_wrap():
            self.skipTest("Neovim 0.13 Lua expr callback composition test")
        self.editor.exec_lua("""
            vim.o.scrolloff = 3
            vim.o.display = 'lastline'
            local display = require('mdwrap.display')
            vim.keymap.set({'n', 'x'}, 'j', function()
                return vim.v.count == 0 and display.motion('gj') or 'j'
            end, { expr = true })
            vim.keymap.set({'n', 'x'}, 'k', function()
                return vim.v.count == 0 and display.motion('gk') or 'k'
            end, { expr = true })
        """)
        paragraphs = [
            f"第{idx}段包含足够折成四行的中文长句以便测试公开组合接口与计数物理行分支的协同效果，这里继续补充文字直到折满四行。"
            for idx in range(1, 9)
        ]
        self.render(
            paragraphs,
            width=44,
            display_options={"wrap_sentence": True, "max_width": 36, "right_margin": 0},
        )
        result = self.editor.exec_lua("""
            -- Auto mode must not shadow the user's Lua callback on j/k with a buffer-local map
            local j_buf_auto = vim.fn.maparg('j', 'n', false, true).buffer or 0
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            -- Counted 2j uses physical 'j' branch -> moves to line 3!
            vim.api.nvim_feedkeys('2j', 'mx', false)
            vim.cmd('redraw!')
            local after_2j_line = vim.fn.line('.')
            -- Uncounted j/k uses display.motion('gj'/'gk') -> smooth skipcol scrolling!
            for _ = 1, 14 do
                vim.api.nvim_feedkeys('j', 'mx', false)
                vim.cmd('redraw!')
            end
            local skip_seen = false
            for _ = 1, 8 do
                vim.api.nvim_feedkeys('k', 'mx', false)
                vim.cmd('redraw!')
                if vim.fn.winsaveview().skipcol > 0 then skip_seen = true end
            end
            -- Explicit keys = {'j', 'k'} also preserves v:count branches on plain Lua expr callbacks!
            vim.keymap.set({'n', 'x'}, 'j', function()
                return vim.v.count == 0 and 'gj' or 'j'
            end, { expr = true })
            vim.keymap.set({'n', 'x'}, 'k', function()
                return vim.v.count == 0 and 'gk' or 'k'
            end, { expr = true })
            require('mdwrap.display').configure({
                wrap_sentence = true, max_width = 36, right_margin = 0,
                smooth_scroll = { keys = { 'j', 'k' } },
            })
            require('mdwrap.display').refresh()
            local j_buf_explicit = vim.fn.maparg('j', 'n', false, true).buffer or 0
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            vim.api.nvim_feedkeys('2j', 'mx', false)
            vim.cmd('redraw!')
            local explicit_2j_line = vim.fn.line('.')
            for _ = 1, 14 do
                vim.api.nvim_feedkeys('j', 'mx', false)
                vim.cmd('redraw!')
            end
            local explicit_skip_seen = false
            for _ = 1, 8 do
                vim.api.nvim_feedkeys('k', 'mx', false)
                vim.cmd('redraw!')
                if vim.fn.winsaveview().skipcol > 0 then explicit_skip_seen = true end
            end
            -- smooth_scroll = false must disable display.motion() even when user natively enables smoothscroll
            vim.o.smoothscroll = true
            vim.wo[0].smoothscroll = true
            require('mdwrap.display').configure({
                wrap_sentence = true, max_width = 36, right_margin = 0,
                smooth_scroll = false,
            })
            require('mdwrap.display').refresh()
            vim.cmd('normal! gg0')
            vim.cmd('redraw!')
            for _ = 1, 13 do vim.cmd('normal! gj') end
            vim.cmd('redraw!')
            local motion_when_disabled = require('mdwrap.display').motion('gj')
            return {
                j_buf_auto = j_buf_auto,
                after_2j_line = after_2j_line,
                skip_seen = skip_seen,
                j_buf_explicit = j_buf_explicit,
                explicit_2j_line = explicit_2j_line,
                explicit_skip_seen = explicit_skip_seen,
                motion_when_disabled = motion_when_disabled,
            }
        """)
        self.assertEqual(result["j_buf_auto"], 0)
        self.assertEqual(result["after_2j_line"], 3)
        self.assertTrue(result["skip_seen"])
        self.assertEqual(result["j_buf_explicit"], 1)
        self.assertEqual(result["explicit_2j_line"], 3)
        self.assertTrue(result["explicit_skip_seen"])
        self.assertEqual(result["motion_when_disabled"], "gj")

    def test_normal_x_and_operator_commands_do_not_release_display(self):
        line = "这是一段用来测试普通模式下删除文字时不会短暂关闭折行渲染的中文段落。"
        other = "First sentence. Second sentence. Last sentence."
        self.render(
            [line, "", other],
            width=40,
            display_options={"max_width": 24, "wrap_sentence": True},
        )
        self.editor.exec_lua("""
            _G.option_writes = {}
            local setter = vim.api.nvim_set_option_value
            vim.api.nvim_set_option_value = function(name, value, opts)
                _G.option_writes[#_G.option_writes + 1] = { name, value }
                return setter(name, value, opts)
            end
            _G.dropped_frames = {}
            vim.api.nvim_set_decoration_provider(vim.api.nvim_create_namespace('test.x.trace'), {
                on_win = function(_, win, buf)
                    local count = 0
                    for name, ns in pairs(vim.api.nvim_get_namespaces()) do
                        if name:match('^mdwrap%.display%.') then
                            count = count + #vim.api.nvim_buf_get_extmarks(buf, ns, 0, -1, {})
                        end
                    end
                    if not vim.wo[win].wrap or count == 0 then
                        _G.dropped_frames[#_G.dropped_frames + 1] = {
                            mode = vim.api.nvim_get_mode().mode,
                            wrap = vim.wo[win].wrap,
                            marks = count,
                        }
                    end
                end,
            })
        """)
        for keys in ("x", "x", "lX", "yy", "i\x0fx\x1b"):
            with self.subTest(keys=keys):
                self.editor.input(keys)
                self.settle()
                self.assertTrue(self.option("wrap"))
                self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
        self.assertEqual(self.editor.exec_lua("return _G.option_writes"), [])
        self.assertEqual(self.editor.exec_lua("return _G.dropped_frames"), [])
        self.assertEqual(
            self.editor.current.buffer[0],
            "用来测试普通模式下删除文字时不会短暂关闭折行渲染的中文段落。",
        )

    def test_operator_pending_modes_preserve_display_and_conceal(self):
        line = "中" * 6 + "**粗体**" + "中" * 16
        self.render(
            [line, "", line],
            width=40,
            display_options={"max_width": 20, "wrap_sentence": True},
        )
        before_rows = self.rows(6)
        before_marks = self.marks()
        self.editor.exec_lua("""
            _G.option_writes = {}
            local setter = vim.api.nvim_set_option_value
            vim.api.nvim_set_option_value = function(name, value, opts)
                _G.option_writes[#_G.option_writes + 1] = { name, value }
                return setter(name, value, opts)
            end
        """)
        for keys, expected_mode in (
            ("d", "no"),
            ("dv", "nov"),
            ("dV", "noV"),
            ("d\x16", "no\x16"),
        ):
            with self.subTest(mode=expected_mode):
                self.editor.input(keys)
                self.settle()
                self.assertEqual(self.editor.api.get_mode()["mode"], expected_mode)
                self.assertTrue(self.option("wrap"))
                self.assertEqual(self.marks(), before_marks)
                self.assertEqual(self.rows(6), before_rows)
                self.editor.input("\x1b")
                self.settle()
                self.assertEqual(self.editor.api.get_mode()["mode"], "n")
                self.assertEqual(self.rows(6), before_rows)
        self.assertEqual(self.editor.exec_lua("return _G.option_writes"), [])

    @unittest.skipUnless(RENDER.is_dir(), "render-markdown checkout unavailable")
    def test_real_renderer_normal_x_does_not_flicker_even_when_no_unrendered(self):
        self.editor.exec_lua("""
            _G.option_writes = {}
            local setter = vim.api.nvim_set_option_value
            vim.api.nvim_set_option_value = function(name, value, opts)
                if name == 'wrap' or name == 'linebreak' or name == 'breakindent'
                    or name == 'list' or name == 'showbreak' then
                    _G.option_writes[#_G.option_writes + 1] = { name, value }
                end
                return setter(name, value, opts)
            end
        """)
        for render_modes in (True, ["n"]):
            with self.subTest(render_modes=render_modes):
                self.setup_renderer(
                    {"max_width": 24, "wrap_sentence": True},
                    {"render_modes": render_modes},
                )
                line = "First sentence. **Bold** [Link](https://x). Last sentence."
                self.source([line, "", line])
                self.settle()
                self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
                self.editor.exec_lua("_G.option_writes = {}")
                self.editor.input("x")
                self.settle()
                self.assertEqual(self.editor.exec_lua("return _G.option_writes"), [])
                self.assertTrue(self.option("wrap"))
                self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})
                self.assertEqual(self.editor.current.buffer[0], line[1:])
                if render_modes == ["n"]:
                    self.editor.input("d")
                    self.settle()
                    self.assertFalse(self.marks())
                    self.assertFalse(self.option("wrap"))
                    self.editor.input("\x1b")
                    self.settle()
                    self.assertTrue(self.option("wrap"))
                    self.assertEqual({mark[1] for mark in self.marks()}, {0, 2})


if __name__ == "__main__":
    if os.environ.get("REQUIRE_RENDER_MARKDOWN") and not RENDER.is_dir():
        raise SystemExit(
            "RENDER_MARKDOWN_PATH must point to the integration-test checkout"
        )
    unittest.main(verbosity=2)

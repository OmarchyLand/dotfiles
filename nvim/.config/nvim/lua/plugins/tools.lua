-- Git blame, GitHub (octo), and autosave.
---@type LazySpec
return {
  {
    "pwntester/octo.nvim",
    cmd = "Octo",
    dependencies = { "nvim-lua/plenary.nvim", "folke/snacks.nvim", "nvim-tree/nvim-web-devicons" },
    opts = { picker = "snacks", enable_builtin = true },
    config = function(_, opts)
      require("octo").setup(opts)

      -- Octo's snacks provider has no pending_threads picker, so it falls back
      -- to vim.ui.select and loses the thread preview. Replace it with a snacks
      -- picker that previews the diff hunk and every comment in the thread.
      require("octo.picker").pending_threads = function(threads)
        local items, seen = {}, {}
        for _, thread in ipairs(threads) do
          -- Octo adds a thread once per pending comment, so drop repeats.
          if not seen[thread] then
            seen[thread] = true
            local first = (thread.startLine and thread.startLine ~= vim.NIL) and thread.startLine or thread.line
            local range = first == thread.line and tostring(thread.line) or (first .. "-" .. thread.line)
            local nodes = thread.comments and thread.comments.nodes or {}
            local body = nodes[1] and nodes[1].body or ""
            table.insert(items, {
              thread = thread,
              label = thread.path .. ":" .. range,
              text = thread.path .. ":" .. range .. " " .. body,
              snippet = (body:gsub("%s+", " ")),
            })
          end
        end

        Snacks.picker.pick {
          title = "Pending Review Comments",
          items = items,
          format = function(item)
            return {
              { item.label, "SnacksPickerFile" },
              { "  " },
              { item.snippet, "SnacksPickerComment" },
            }
          end,
          preview = function(ctx)
            local thread = ctx.item.thread
            local nodes = thread.comments and thread.comments.nodes or {}
            local lines = { "# " .. ctx.item.label .. (thread.diffSide and ("  (" .. thread.diffSide .. ")") or ""), "" }
            local hunk = nodes[1] and nodes[1].diffHunk
            if hunk and hunk ~= vim.NIL and hunk ~= "" then
              table.insert(lines, "```diff")
              vim.list_extend(lines, vim.split(hunk, "\n", { plain = true }))
              vim.list_extend(lines, { "```", "" })
            end
            for _, c in ipairs(nodes) do
              local author = c.author and c.author.login or "unknown"
              local pending = c.pullRequestReview and c.pullRequestReview.state == "PENDING"
              table.insert(lines, "## " .. author .. (pending and " · pending" or ""))
              vim.list_extend(lines, vim.split(((c.body or ""):gsub("\r\n?", "\n")), "\n", { plain = true }))
              table.insert(lines, "")
            end
            ctx.preview:reset()
            ctx.preview:set_lines(lines)
            ctx.preview:highlight { ft = "markdown" }
          end,
          confirm = function(picker, item)
            picker:close()
            if item then require("octo.reviews").jump_to_pending_review_thread(item.thread) end
          end,
        }
      end
    end,
    keys = {
      { "<Leader>Oo", "<Cmd>Octo<CR>", desc = "Octo actions" },
      { "<Leader>Op", "<Cmd>Octo pr list<CR>", desc = "List PRs" },
      { "<Leader>Oi", "<Cmd>Octo issue list<CR>", desc = "List issues" },
      { "<Leader>Or", "<Cmd>Octo review<CR>", desc = "Review current PR" },
      { "<Leader>Oc", "<Cmd>Octo review comments<CR>", desc = "Pending review comments" },
      { "<Leader>Os", "<Cmd>Octo search<CR>", desc = "Search GitHub" },
    },
    specs = {
      {
        "AstroNvim/astrocore",
        opts = function(_, opts)
          -- A desc-only mapping is how AstroNvim registers a which-key group.
          opts.mappings = opts.mappings or {}
          opts.mappings.n = opts.mappings.n or {}
          opts.mappings.n["<Leader>O"] = { desc = "󰊤 GitHub (Octo)" }

          -- Octo's buffer-local <LocalLeader> mappings ship without group names,
          -- so label each prefix whenever an Octo buffer is entered.
          local groups = {
            { "<LocalLeader>a", group = "Assignees" },
            { "<LocalLeader>c", group = "Comments" },
            { "<LocalLeader>d", group = "Discussions" },
            { "<LocalLeader>g", group = "Go to" },
            { "<LocalLeader>i", group = "Issues" },
            { "<LocalLeader>l", group = "Labels" },
            { "<LocalLeader>n", group = "Notifications" },
            { "<LocalLeader>p", group = "Pull request" },
            { "<LocalLeader>pr", group = "Rebase" },
            { "<LocalLeader>ps", group = "Squash" },
            { "<LocalLeader>r", group = "Reactions / threads" },
            { "<LocalLeader>s", group = "Suggestions / stack" },
            { "<LocalLeader>v", group = "Reviews / reviewers" },
          }
          local function label(args)
            local ok, wk = pcall(require, "which-key")
            if not ok or vim.b[args.buf].octo_wk_labelled then return end
            vim.b[args.buf].octo_wk_labelled = true
            local spec = vim.deepcopy(groups)
            spec.buffer = args.buf
            spec.mode = { "n", "x" }
            wk.add(spec)
          end

          opts.autocmds = opts.autocmds or {}
          opts.autocmds.octo_which_key = {
            { event = "FileType", pattern = { "octo", "octo_panel" }, desc = "Label Octo key groups", callback = label },
            { event = "BufEnter", pattern = "octo://*", desc = "Label Octo review key groups", callback = label },
          }
        end,
      },
    },
  },

  {
    "FabijanZulj/blame.nvim",
    cmd = "BlameToggle",
    opts = {},
    keys = { { "<Leader>gB", "<Cmd>BlameToggle<CR>", desc = "Toggle git blame" } },
    dependencies = {
      { "AstroNvim/astroui", opts = { status = { winbar = { enabled = { filetype = { "blame" } } } } } },
    },
  },

  {
    "okuuva/auto-save.nvim",
    event = { "User AstroFile", "InsertEnter" },
    dependencies = {
      "AstroNvim/astrocore",
      opts = {
        autocmds = {
          -- don't run format-on-save for autosaves
          autoformat_toggle = {
            {
              event = "User",
              pattern = "AutoSaveWritePre",
              desc = "Disable autoformat before saving",
              callback = function()
                vim.g.OLD_AUTOFORMAT = vim.g.autoformat
                vim.g.autoformat = false
                local old = {}
                for _, bufnr in ipairs(vim.api.nvim_list_bufs()) do
                  if vim.b[bufnr].autoformat then
                    table.insert(old, bufnr)
                    vim.b[bufnr].autoformat = false
                  end
                end
                vim.g.OLD_AUTOFORMAT_BUFFERS = old
              end,
            },
            {
              event = "User",
              pattern = "AutoSaveWritePost",
              desc = "Re-enable autoformat after saving",
              callback = function()
                vim.g.autoformat = vim.g.OLD_AUTOFORMAT
                for _, bufnr in ipairs(vim.g.OLD_AUTOFORMAT_BUFFERS or {}) do
                  vim.b[bufnr].autoformat = true
                end
              end,
            },
          },
        },
      },
    },
    opts = {},
  },
}

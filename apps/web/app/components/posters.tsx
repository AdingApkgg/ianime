import {seriesPath} from "../lib/urls";
import { Link } from "react-router";
import type { availableBoards, card } from "../lib/popular.server";
import { statusLabels } from "../lib/library-filters";
import "./posters.css";
type Card = ReturnType<typeof card>;
type Board = typeof availableBoards[number];

export function BoardTabs({boards, active, url, library}: {
  boards: Board[]; active?: Board; url: (board?: Board)=>string; library?:boolean;
}) {
  if (!boards.length) return null;
  return <div className="board-tabs" role="navigation" aria-label="Bangumi 榜单">
    {library && <Link to={url()} aria-current={!active ? "page":undefined}>全库</Link>}
    {boards.map(board=><Link key={board.key} to={url(board)} preventScrollReset
      aria-current={active?.key===board.key ? "page":undefined}>{board.label}</Link>)}
  </div>;
}

function posterInfo(s:Card) {
  const progress = s.episodes>0 && s.latest>0 && (s.status==="airing" || s.latest!==s.episodes)
    ? "可看到第 "+s.latest+" 集" : "";
  const tags = s.tags.filter(t=>t!==s.format && t!==String(s.year)).slice(0,2);
  return [progress,...tags].filter(Boolean).join(" · ");
}

export function Posters({items,board}: {items: Card[]; board?:Board}) {
  return <div className="posters">{items.map(s=>
    <Link className="poster" to={seriesPath(s)} key={s.slug}>
      <div><img src={s.poster} alt="" loading="lazy" referrerPolicy="no-referrer" />
        {s.score>0 && <em className="cover-score">★ {s.score.toFixed(1)}</em>}
        {board && s.ranks?.[board.key] && <b>#{s.ranks[board.key]}</b>}
        {s.episodes>0 ? <span>可看 {s.episodes} 集</span> :
          s.pending>0 ? <span className="pending-badge">待解析 {s.pending} 集</span> :
          <span className="poster-empty">{s.offline?"线路信息待刷新":"暂无线路"}</span>}
      </div>
      <h3 title={s.title}>{s.title}</h3>
      <p className="poster-meta">{s.year ? s.year+" 年":"年份待定"} {s.format && <em>{s.format}</em>}

      </p>
      <small className="poster-info">
        {s.status && <em data-status={s.status}>{statusLabels[s.status]}</em>}{posterInfo(s)}
      </small>
    </Link>)}</div>;
}

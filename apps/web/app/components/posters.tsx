import { Link } from "react-router";
import type { availableBoards, card } from "../lib/popular.server";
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

export function Posters({items,board}: {items: Card[]; board?:Board}) {
  return <div className="posters">{items.map(s=>
    <Link className="poster" to={"/anime/"+s.slug} key={s.slug}>
      <div><img src={s.poster} alt="" loading="lazy" referrerPolicy="no-referrer" />
        {board && s.ranks?.[board.key] && <b>#{s.ranks[board.key]}</b>}
        {s.episodes>0 ? <span>可看 {s.episodes} 集</span> :
          s.pending>0 && <span className="pending-badge">待解析 {s.pending} 集</span>}
      </div>
      <h3 title={s.title}>{s.title}</h3>
      <p>{s.year} 年 {s.score>0 && <strong>★ {s.score.toFixed(1)}</strong>}</p>
    </Link>)}</div>;
}
